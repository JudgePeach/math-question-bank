package probe

import (
	"compress/gzip"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"mathbank.local/link/internal/access"
)

// Library is the *only* attachment point for desktop data. The mobile caller
// never selects a URL, path, user, permission, local token or method.
type Library struct {
	Directory string
	Project   string
	// Only the parent process can attach a managed connection.
	pipe *Bridge
}

func NewLibrary(directory string) *Library {
	if !filepath.IsAbs(directory) {
		return nil
	}
	h := sha256.Sum256([]byte(filepath.Clean(directory)))
	return &Library{Directory: directory, Project: hex.EncodeToString(h[:])}
}

// Installed beside the local source tree. A detached app remains usable for
// the sample test, but never silently discovers a different user's project.
func InstalledLibrary() *Library {
	exe, err := os.Executable()
	if err != nil {
		return nil
	}
	for dir := filepath.Dir(exe); dir != filepath.Dir(dir); dir = filepath.Dir(dir) {
		if filepath.Base(dir) == "mobile-link" {
			root := filepath.Dir(dir)
			if f, e := os.Stat(filepath.Join(root, "mathbank", "paths.py")); e == nil && f.Mode().IsRegular() {
				return NewLibrary(filepath.Join(root, ".system_generated", "mobile-link"))
			}
		}
	}
	return nil
}
func (lib *Library) Ready() bool {
	if lib != nil && lib.pipe != nil {
		return lib.pipe.ctx.Err() == nil
	}
	return lib != nil && private(lib.Directory, os.ModeDir) && private(filepath.Join(lib.Directory, "link.sock"), os.ModeSocket) && private(filepath.Join(lib.Directory, "session"), 0)
}
func (lib *Library) scope(s access.Status) string {
	if lib == nil || s.Project != lib.Project || !access.ScopeValid(s.Scope) {
		return "sample"
	}
	return s.Scope
}

var errDesktop = errors.New("desktop unavailable")

func (lib *Library) exchange(ctx context.Context, s access.Status, body json.RawMessage) (json.RawMessage, error) {
	if !lib.Ready() {
		return nil, errDesktop
	}
	if lib.pipe != nil {
		return lib.pipe.exchange(ctx, s.Pairing, lib.scope(s), body)
	}
	auth, e := os.ReadFile(filepath.Join(lib.Directory, "session"))
	if e != nil || len(auth) != 64 {
		return nil, errDesktop
	}
	payload, e := json.Marshal(struct {
		Pairing string          `json:"pairing"`
		Scope   string          `json:"scope"`
		Auth    string          `json:"auth"`
		Body    json.RawMessage `json:"body"`
	}{s.Pairing, lib.scope(s), string(auth), body})
	if e != nil || len(payload) > 4<<20 {
		return nil, errDesktop
	}
	conn, e := (&net.Dialer{Timeout: 2 * time.Second}).DialContext(ctx, "unix", filepath.Join(lib.Directory, "link.sock"))
	if e != nil {
		return nil, errDesktop
	}
	defer conn.Close()
	_ = conn.SetDeadline(time.Now().Add(30 * time.Second))
	var header [4]byte
	binary.BigEndian.PutUint32(header[:], uint32(len(payload)))
	if _, e = conn.Write(header[:]); e != nil {
		return nil, errDesktop
	}
	if _, e = conn.Write(payload); e != nil {
		return nil, errDesktop
	}
	if _, e = io.ReadFull(conn, header[:]); e != nil {
		return nil, errDesktop
	}
	n := binary.BigEndian.Uint32(header[:])
	if n < 2 || n > 4<<20 {
		return nil, errDesktop
	}
	result := make([]byte, n)
	if _, e = io.ReadFull(conn, result); e != nil || !json.Valid(result) {
		return nil, errDesktop
	}
	return result, nil
}

var librarySlots = make(chan struct{}, 8)

var compressors = sync.Pool{New: func() any {
	gz, _ := gzip.NewWriterLevel(io.Discard, gzip.BestSpeed)
	return gz
}}

// Never compress the dashboard, secrets or pairing challenges. Pages with
// answers and repeated formula markup are particularly good gzip candidates.
func sendLibrary(w http.ResponseWriter, r *http.Request, data []byte) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Add("Vary", "Accept-Encoding")
	if len(data) > 1024 {
		for _, encoding := range strings.Split(r.Header.Get("Accept-Encoding"), ",") {
			if strings.TrimSpace(encoding) == "gzip" {
				w.Header().Set("Content-Encoding", "gzip")
				gz := compressors.Get().(*gzip.Writer)
				gz.Reset(w)
				_, _ = gz.Write(data)
				_ = gz.Close()
				gz.Reset(io.Discard)
				compressors.Put(gz)
				return
			}
		}
	}
	_, _ = w.Write(data)
}

// An already-approved phone can request its first page with the initial
// status. Never use a client-supplied operation or bypass the final grant check.
func (p Phone) firstPage(ctx context.Context, status access.Status) json.RawMessage {
	select {
	case librarySlots <- struct{}{}:
		defer func() { <-librarySlots }()
	default:
		return nil
	}
	body, err := p.Library.exchange(ctx, status, json.RawMessage(`{"action":"search","data":{"page":1,"expand":true,"home":true}}`))
	if err != nil || len(body) > 1<<20 {
		return nil
	}
	return body
}

func (p Phone) libraryRequest(w http.ResponseWriter, r *http.Request, peer access.Identity, token, pairing string) {
	select {
	case librarySlots <- struct{}{}:
		defer func() { <-librarySlots }()
	default:
		problem(w, 429, "busy")
		return
	}
	body, e := io.ReadAll(http.MaxBytesReader(w, r.Body, 4<<20))
	if e != nil || !json.Valid(body) {
		problem(w, 400, "invalid")
		return
	}
	status, e := p.Store.Status(peer, token, "", false)
	if e != nil || status.Pairing != pairing || p.Library.scope(status) == "sample" {
		problem(w, 403, "forbidden")
		return
	}
	reply, e := p.Library.exchange(r.Context(), status, body)
	if e != nil {
		problem(w, 503, "desktop")
		return
	}
	latest, err := p.Store.Status(peer, token, "", false)
	if err != nil || latest.Pairing != pairing || p.Library.scope(latest) != p.Library.scope(status) {
		problem(w, 403, "forbidden")
		return
	}
	sendLibrary(w, r, reply)
}

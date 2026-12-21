package probe

import (
	"bytes"
	"compress/gzip"
	"context"
	"encoding/binary"
	"encoding/json"
	"io"
	"net"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"mathbank.local/link/internal/access"
)

func TestFirstPageIsBoundToGrant(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("Legacy Mac Unix socket")
	}
	root, err := os.MkdirTemp("/tmp", "mbl-home-")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { os.RemoveAll(root) })
	store, err := access.Open(root)
	if err != nil {
		t.Fatal(err)
	}
	lib := NewLibrary(root)
	handler := Phone{Store: store, Library: lib, Host: hostname,
		Identify: func(context.Context, string) (access.Identity, error) { return stub, nil }}.Handler()
	pairing := authorize(t, store, handler)
	path := filepath.Join(root, "link.sock")
	ln, err := net.ListenUnix("unix", &net.UnixAddr{Name: path, Net: "unix"})
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	os.Chmod(path, 0600)
	if err := os.WriteFile(filepath.Join(root, "session"), []byte(strings.Repeat("a", 64)), 0600); err != nil {
		t.Fatal(err)
	}
	// Neither unapproved nor sample-only devices can trigger a library read.
	for _, token := range []string{phoneKey, strings.Repeat("c", 64)} {
		w := do(handler, "GET", "/v1/status", token, nil, "X-Link-Home", "1")
		if w.Code != 200 || strings.Contains(w.Body.String(), `"home"`) {
			t.Fatal("unexpected first page")
		}
	}
	if err := store.Grant(pairing, lib.Project, "read"); err != nil {
		t.Fatal(err)
	}
	if w := do(handler, "GET", "/v1/status", phoneKey, nil); w.Code != 200 || strings.Contains(w.Body.String(), `"home"`) {
		t.Fatal("heartbeat attempted first page")
	}
	for _, change := range []bool{false, true} {
		done := make(chan error, 1)
		go func() {
			ln.SetDeadline(time.Now().Add(3 * time.Second))
			c, e := ln.Accept()
			if e != nil {
				done <- e
				return
			}
			defer c.Close()
			c.SetDeadline(time.Now().Add(3 * time.Second))
			var size uint32
			if e = binary.Read(c, binary.BigEndian, &size); e != nil {
				done <- e
				return
			}
			payload := make([]byte, size)
			if _, e = io.ReadFull(c, payload); e != nil {
				done <- e
				return
			}
			var input struct {
				Pairing, Scope string
				Body           struct {
					Action string
					Data   struct {
						Page         int
						Expand, Home bool
					}
				}
			}
			if e = json.Unmarshal(payload, &input); e != nil {
				done <- e
				return
			}
			if input.Pairing != pairing || input.Scope != "read" || input.Body.Action != "search" ||
				input.Body.Data.Page != 1 || !input.Body.Data.Expand || !input.Body.Data.Home {
				done <- access.ErrDenied
				return
			}
			if change {
				if e = store.Grant(pairing, lib.Project, "sample"); e != nil {
					done <- e
					return
				}
			}
			data := []byte(`{"items":[{"content":"` + strings.Repeat("fixture ", 500) + `"}]}`)
			if e = binary.Write(c, binary.BigEndian, uint32(len(data))); e != nil {
				done <- e
				return
			}
			_, e = c.Write(data)
			done <- e
		}()
		w := do(handler, "GET", "/v1/status", phoneKey, nil, "X-Link-Home", "1", "Accept-Encoding", "br, gzip")
		if e := <-done; e != nil {
			t.Fatal(e)
		}
		if change {
			if w.Code != 403 || bytes.Contains(w.Body.Bytes(), []byte("fixture")) || w.Header().Get("Content-Encoding") != "" {
				t.Fatal("permission downgrade leaked a page")
			}
			continue
		}
		if w.Code != 200 || w.Header().Get("Content-Encoding") != "gzip" || w.Body.Len() >= 1000 || w.Header().Get("Cache-Control") != "no-store" {
			t.Fatal("first page encoding", w.Code, w.Body.Len())
		}
		gz, e := gzip.NewReader(w.Body)
		if e != nil {
			t.Fatal(e)
		}
		b, e := io.ReadAll(gz)
		gz.Close()
		if e != nil || !json.Valid(b) || !bytes.Contains(b, []byte(`"home":{"items"`)) || !bytes.Contains(b, []byte("fixture")) {
			t.Fatal("wrong compressed payload")
		}
	}
}

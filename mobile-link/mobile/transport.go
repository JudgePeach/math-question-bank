// Package mobile is the deliberately small gomobile surface of the Android app.
package mobile

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/netip"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"

	"mathbank.local/link/internal/lan"
	"mathbank.local/link/internal/tail"
	"tailscale.com/client/local"
	"tailscale.com/ipn/ipnstate"
	"tailscale.com/net/tsaddr"
	"tailscale.com/tailcfg"
	"tailscale.com/tsnet"
)

type node struct {
	lan        lan.Target
	server     *tsnet.Server
	local      *local.Client
	client     *http.Client
	root       string
	mode       string
	cancelWarm context.CancelFunc // guarded by state, at most one discovery per node
}

var state struct {
	sync.Mutex
	current *node
}

func packed(data any) string           { b, _ := json.Marshal(data); return string(b) }
func failed(code string) string        { return packed(map[string]string{"error": code}) }
func CanonicalHost(text string) string { return tail.Host(text) }

func (n *node) dial(ctx context.Context, network, addr string) (net.Conn, error) {
	ctx, cancel := context.WithTimeout(ctx, 14*time.Second)
	defer cancel()
	host, port, err := net.SplitHostPort(addr)
	if err != nil || port != "443" || tail.Host(host) == "" {
		return nil, errors.New("invalid private address")
	}
	if n.server != nil {
		st, err := n.local.Status(ctx)
		if err != nil {
			return nil, err
		}
		if st.BackendState == "NeedsLogin" || st.BackendState == "NeedsMachineAuth" {
			return nil, errLogin
		}
		for _, p := range st.Peer {
			if !strings.EqualFold(strings.TrimSuffix(p.DNSName, "."), host) {
				continue
			}
			if e := n.checkPeer(host, p); e != nil {
				return nil, e
			}
			for _, ip := range p.TailscaleIPs {
				if tsaddr.IsTailscaleIP(ip) {
					return n.server.Dial(ctx, "tcp", net.JoinHostPort(ip.String(), "443"))
				}
			}
		}
		return nil, errPeer
	}
	// In system mode use only the platform VPN's own private DNS answers.
	ips, err := net.DefaultResolver.LookupNetIP(ctx, "ip", host)
	if err != nil {
		return nil, errPeer
	}
	var d net.Dialer
	for _, ip := range ips {
		ip = ip.Unmap()
		if tsaddr.IsTailscaleIP(ip) {
			conn, e := d.DialContext(ctx, "tcp", netip.AddrPortFrom(ip, 443).String())
			if e == nil {
				return conn, nil
			}
			err = e
		}
	}
	if err != nil {
		return nil, err
	}
	return nil, errPeer
}

var errPeer = errors.New("peer is not in this private network")
var errLogin = errors.New("login required")
var errChanged = errors.New("desktop identity changed")
var errStore = errors.New("device store unavailable")

// LAN mode never starts a Tailscale node or uses its DNS or relay services.
func Start(dir, mode string) string {
	state.Lock()
	defer state.Unlock()
	if mode != "embedded" && mode != "system" && mode != "lan" {
		return failed("mode")
	}
	if n := state.current; n != nil && n.mode == mode && n.root == dir {
		return packed(map[string]string{"mode": mode})
	}
	if state.current != nil {
		stopLocked()
	}
	if err := os.MkdirAll(dir, 0700); err != nil {
		return failed("storage")
	}
	n := &node{mode: mode, root: dir}
	tr := &http.Transport{DialContext: n.dial, ForceAttemptHTTP2: true, MaxConnsPerHost: 4, IdleConnTimeout: 45 * time.Second, TLSHandshakeTimeout: 18 * time.Second, TLSClientConfig: &tls.Config{MinVersion: tls.VersionTLS12}}
	if mode == "embedded" {
		s, e := tail.New(filepath.Join(dir, "node"), "mb-mobile")
		if e != nil {
			return failed("storage")
		}
		configure(s, tr)
		n.server = s
		n.local, e = s.LocalClient()
		if e != nil {
			s.Close()
			return failed("startup")
		}
	}
	n.client = &http.Client{Transport: tr, Timeout: 90 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	if mode == "lan" {
		if t, e := lan.Load(dir); e == nil {
			if n.useLAN(t) != nil {
				return failed("storage")
			}
		}
	}
	state.current = n
	return packed(map[string]string{"mode": mode})
}
func stopLocked() {
	n := state.current
	state.current = nil
	if n.cancelWarm != nil {
		n.cancelWarm()
	}
	n.client.CloseIdleConnections()
	if n.server != nil {
		n.server.Close()
	}
}
func Stop() {
	state.Lock()
	defer state.Unlock()
	if state.current != nil {
		stopLocked()
	}
}
func current() *node { state.Lock(); defer state.Unlock(); return state.current }

// WarmLastPeer lets the embedded node negotiate a path while the WebView
// loads. Only the previously confirmed desktop may receive a single Tailscale
// discovery ping. This never creates trust, sends an app credential, calls
// the desktop API or substitutes for the normal Running / HTTPS checks.
func WarmLastPeer(host string) {
	if host == "" || tail.Host(host) != host {
		return
	}
	state.Lock()
	defer state.Unlock()
	n := state.current
	if n == nil || n.mode != "embedded" || n.local == nil || n.cancelWarm != nil {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	n.cancelWarm = cancel
	go func() {
		defer cancel()
		for _, delay := range []time.Duration{0, 80, 160, 320, 640, 800} {
			select {
			case <-ctx.Done():
				return
			case <-time.After(delay * time.Millisecond):
			}
			st, err := n.local.Status(ctx)
			if err != nil || st.BackendState == "Running" || st.BackendState == "NeedsMachineAuth" {
				return
			}
			if st.BackendState != "Starting" {
				continue
			}
			for _, peer := range st.Peer {
				if !strings.EqualFold(strings.TrimSuffix(peer.DNSName, "."), host) {
					continue
				}
				if n.matchPeer(host, peer, false) != nil {
					return
				}
				for _, ip := range peer.TailscaleIPs {
					if tsaddr.IsTailscaleIP(ip) {
						_, _ = n.local.Ping(ctx, ip, tailcfg.PingDisco)
						return
					}
				}
			}
		}
	}()
}

// Offer only MathBank-style names supplied by the authenticated private map.
// A suggested host still needs normal HTTPS verification and owner approval.
func Desks() string {
	n := current()
	if n == nil || n.local == nil {
		return packed([]string{})
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	st, err := n.local.Status(ctx)
	if err != nil {
		return failed("offline")
	}
	names := []string{}
	for _, p := range st.Peer {
		host := tail.Host(strings.TrimSuffix(p.DNSName, "."))
		if p.Online && (strings.HasPrefix(host, "mb-desk.") || strings.HasPrefix(host, "mb-desk-")) {
			names = append(names, host)
		}
	}
	sort.Strings(names)
	return packed(names[:min(8, len(names))])
}

func State() string {
	n := current()
	if n == nil {
		return failed("offline")
	}
	out := map[string]any{"mode": n.mode, "state": "Running"}
	if n.mode == "lan" {
		out["lanHost"] = n.lan.Name()
	}
	if n.server != nil {
		ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		st, e := tail.Read(ctx, n.local)
		if e != nil {
			return failed("offline")
		}
		out["state"] = st.BackendState
		out["canLogin"] = tail.LoginURL(st.AuthURL) != ""
	}
	return packed(out)
}

// LoginURL is used by Kotlin only. The login capability never enters the web renderer.
func LoginURL() string {
	n := current()
	if n == nil || n.local == nil {
		return ""
	}
	ctx, cancel := context.WithTimeout(context.Background(), 6*time.Second)
	defer cancel()
	st, err := tail.Read(ctx, n.local)
	if err != nil {
		return ""
	}
	if target := tail.LoginURL(st.AuthURL); target != "" {
		return target
	}
	if st.BackendState == "NeedsLogin" {
		_ = n.local.StartLoginInteractive(ctx)
	}
	return ""
}

var idPattern = regexp.MustCompile(`^[a-f0-9]{32}$`)
var keyLock sync.Mutex

func (n *node) file(host, suffix string) string {
	return filepath.Join(n.root, fmt.Sprintf("%x.%s", sha256.Sum256([]byte(n.mode+":"+host)), suffix))
}

// Bind the explicitly selected MagicDNS name to the stable node + owner reported
// by this app's own Tailscale client. IPs, node keys and relay paths may rotate.
// Check before opening a new data connection and sending any pairing credential.
func (n *node) checkPeer(host string, p *ipnstate.PeerStatus) error {
	return n.matchPeer(host, p, true)
}

func (n *node) matchPeer(host string, p *ipnstate.PeerStatus, allowNew bool) error {
	if p.ID == "" || p.UserID == 0 {
		return errPeer
	}
	keyLock.Lock()
	defer keyLock.Unlock()
	path := n.file(host, "peer")
	identity := fmt.Sprintf("%s/%d", p.ID, int64(p.UserID))
	data, e := os.ReadFile(path)
	if os.IsNotExist(e) {
		if !allowNew {
			return errPeer
		}
		if e = os.WriteFile(path, []byte(identity), 0600); e != nil {
			return errStore
		}
		return nil
	}
	if e != nil {
		return errStore
	}
	if string(data) != identity {
		return errChanged
	}
	return nil
}

// Forget is reachable only after explicit confirmation on the original phone.
// A replacement host must never receive the old app credential.
func Forget(host string) string {
	n := current()
	if n == nil {
		return failed("offline")
	}
	host = tail.Host(host)
	if host == "" {
		return failed("host")
	}
	state.Lock()
	if n.cancelWarm != nil {
		n.cancelWarm()
	}
	state.Unlock()
	n.client.CloseIdleConnections()
	keyLock.Lock()
	defer keyLock.Unlock()
	for _, suffix := range []string{"key", "peer"} {
		if e := os.Remove(n.file(host, suffix)); e != nil && !os.IsNotExist(e) {
			return failed("storage")
		}
	}
	return "{}"
}

func (n *node) deviceKey(host string) (string, error) {
	keyLock.Lock()
	defer keyLock.Unlock()
	path := n.file(host, "key")
	key, e := os.ReadFile(path)
	if os.IsNotExist(e) {
		key = make([]byte, 32)
		if _, e = rand.Read(key); e == nil {
			e = os.WriteFile(path, key, 0600)
		}
	}
	if e != nil || len(key) != 32 {
		return "", errors.New("storage")
	}
	return hex.EncodeToString(key), nil
}

// Call constructs each request here, never accepts an arbitrary URL, method or header.
func Call(host, operation, id string, payload []byte) string {
	// A read can overlap a scan or transport change. Snapshot the exact TLS
	// client and LAN invitation together, without locking during network I/O.
	state.Lock()
	n := state.current
	if n == nil {
		state.Unlock()
		return failed("offline")
	}
	client, target := n.client, n.lan
	state.Unlock()
	if n.mode == "lan" {
		if host == "" || host != target.Name() {
			return failed("badQR")
		}
	} else {
		host = tail.Host(host)
	}
	if host == "" {
		return failed("host")
	}
	home := operation == "bootstrap"
	if home {
		operation = "status"
	}
	path := "/v1/" + operation
	method := "GET"
	switch operation {
	case "status", "question":
	case "library":
		if len(payload) < 2 || len(payload) > 4<<20 || !json.Valid(payload) {
			return failed("invalid")
		}
		method = "POST"
	case "pair":
		method = "POST"
	case "receipt", "upload":
		if !idPattern.MatchString(id) {
			return failed("request")
		}
		path += "/" + id
		if operation == "upload" {
			method = "POST"
			if len(payload) == 0 || len(payload) > 2<<20 {
				return failed("size")
			}
		}
	default:
		return failed("request")
	}
	if operation != "upload" && operation != "library" {
		payload = nil
	}
	key, err := n.deviceKey(host)
	if err != nil {
		return failed("storage")
	}
	limit := 20 * time.Second
	if operation == "upload" || operation == "library" {
		limit = 75 * time.Second
	}
	ctx, cancel := context.WithTimeout(context.Background(), limit)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, method, "https://"+host+path, bytes.NewReader(payload))
	if err != nil {
		return failed("request")
	}
	req.Header.Set("X-Link-Device", key)
	if home {
		req.Header.Set("X-Link-Home", "1")
	}
	if n.mode == "lan" && target.Invite != "" && (operation == "status" || operation == "pair") {
		req.Header.Set("X-Link-Invite", target.Invite)
	}
	req.Header.Set("X-MathBank-Link", "1")
	req.Header.Set("Content-Type", "application/octet-stream")
	res, err := client.Do(req)
	if err != nil {
		if errors.Is(err, errNetwork) {
			return failed("localOnly")
		}
		if errors.Is(err, errChanged) {
			return failed("changed")
		}
		if errors.Is(err, errStore) {
			return failed("storage")
		}
		if errors.Is(err, errLogin) {
			return failed("reauth")
		}
		if errors.Is(err, errPeer) {
			return failed("peer")
		}
		var certErr *tls.CertificateVerificationError
		if errors.As(err, &certErr) {
			return failed("certificate")
		}
		if errors.Is(err, context.DeadlineExceeded) {
			return failed("timeout")
		}
		return failed("connection")
	}
	defer res.Body.Close()
	data, err := io.ReadAll(io.LimitReader(res.Body, (4<<20)+1))
	if err != nil || len(data) > 4<<20 || !strings.HasPrefix(res.Header.Get("Content-Type"), "application/json") || !json.Valid(data) {
		return failed("unexpected")
	}
	if n.mode == "lan" && target.Invite != "" && (operation == "status" || operation == "pair") {
		var status struct {
			State string `json:"state"`
		}
		if json.Unmarshal(data, &status) == nil && status.State == "ready" {
			state.Lock()
			defer state.Unlock()
			if n != state.current || n.client != client {
				return failed("offline")
			}
			if n.lan.Save(n.root) != nil {
				return failed("storage")
			}
			n.lan.Invite = ""
		}
	}
	return string(data)
}

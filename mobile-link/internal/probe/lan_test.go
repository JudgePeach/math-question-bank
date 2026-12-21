package probe

import (
	"bytes"
	"context"
	"crypto/tls"
	"encoding/base64"
	"encoding/json"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"mathbank.local/link/internal/access"
	"mathbank.local/link/internal/lan"
)

func localHost(t *testing.T, root string, store *access.Store, lib *Library) (*lan.Host, string, *http.Server) {
	t.Helper()
	host, err := lan.NewHost(root)
	if err != nil {
		t.Fatal(err)
	}
	local, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	srv := &http.Server{Handler: Phone{Store: store, LAN: host, Host: host.Name(), Library: lib}.Handler(), ReadHeaderTimeout: 10 * time.Second}
	go srv.Serve(host.Wrap(local))
	t.Cleanup(func() { srv.Close() })
	return host, local.Addr().String(), srv
}
func TestLocalEnrollment(t *testing.T) {
	root := t.TempDir()
	store, err := access.Open(root)
	if err != nil {
		t.Fatal(err)
	}
	host, addr, _ := localHost(t, root, store, nil)
	store.Window(true)
	ticket := host.Open("192.168.1.100:36990")
	target, err := lan.Parse(ticket)
	if err != nil {
		t.Fatal(err)
	}
	clientRoot := t.TempDir()
	clientConf, err := target.TLS(clientRoot)
	if err != nil {
		t.Fatal(err)
	}
	if clientConf.InsecureSkipVerify || clientConf.MinVersion < tls.VersionTLS13 {
		t.Fatal("TLS policy")
	}
	newClient := func(cfg *tls.Config) *http.Client {
		c := &http.Client{Transport: &http.Transport{TLSClientConfig: cfg, ForceAttemptHTTP2: true, DialContext: func(ctx context.Context, netw, unused string) (net.Conn, error) {
			return (&net.Dialer{}).DialContext(ctx, "tcp", addr)
		}}, Timeout: 4 * time.Second}
		t.Cleanup(c.CloseIdleConnections)
		return c
	}
	doCall := func(c *http.Client, op, invite string, expected int) map[string]any {
		t.Helper()
		method := "GET"
		if op == "pair" {
			method = "POST"
		}
		req, _ := http.NewRequest(method, "https://"+host.Name()+"/v1/"+op, nil)
		req.Header.Set("X-MathBank-Link", "1")
		req.Header.Set("X-Link-Device", phoneKey)
		req.Header.Set("X-Link-Invite", invite)
		res, e := c.Do(req)
		if e != nil {
			if expected == 0 {
				return nil
			}
			t.Fatal(e)
		}
		defer res.Body.Close()
		if res.ProtoMajor != 2 {
			t.Fatal("local client did not negotiate HTTP/2")
		}
		var data map[string]any
		if e = json.NewDecoder(res.Body).Decode(&data); e != nil {
			t.Fatal(e)
		}
		if res.StatusCode != expected {
			t.Fatalf("%s: got %d, want %d", op, res.StatusCode, expected)
		}
		return data
	}
	c := newClient(clientConf)
	doCall(c, "pair", "", 403)
	doCall(c, "question", target.Invite, 403)
	r := doCall(c, "pair", target.Invite, 200)
	if r["state"] != "pending" || host.Opened() {
		t.Fatal("invite not consumed")
	}
	other, _ := target.TLS(t.TempDir())
	doCall(newClient(other), "pair", target.Invite, 403)
	d := store.Snapshot().Pending[0]
	if d.Code != r["code"] {
		t.Fatal("code mismatch")
	}
	if err := store.Decide("allow", d.ID); err != nil {
		t.Fatal(err)
	}
	store.Window(false)
	if doCall(c, "status", "", 200)["route"] != "lan" {
		t.Fatal("wrong channel")
	}
	if doCall(c, "question", "", 200)["id"] != "demo-01" {
		t.Fatal("no sample")
	}
	otherClient := newClient(other)
	doCall(otherClient, "question", "", 403)
	if target.Save(clientRoot) != nil {
		t.Fatal("save")
	}
	saved, e := lan.Load(clientRoot)
	if e != nil || saved.Invite != "" {
		t.Fatal("should not store invitation")
	}
	reopened, err := saved.TLS(clientRoot)
	if err != nil {
		t.Fatal(err)
	}
	doCall(newClient(reopened), "question", "", 200)
	badHost, _ := lan.NewHost(t.TempDir())
	wrong, _ := lan.Parse(badHost.Open("192.168.1.100:36990"))
	wrongConf, _ := wrong.TLS(clientRoot)
	doCall(newClient(wrongConf), "question", "", 0)
	same, _ := lan.NewHost(root)
	if same.Name() != host.Name() {
		t.Fatal("identity rotation on reopen")
	}
	if err := store.Decide("revoke", d.ID); err != nil {
		t.Fatal(err)
	}
	doCall(c, "question", "", 403)
	if info, _ := os.Stat(filepath.Join(root, "lan-mac.json")); info.Mode().Perm() != 0600 {
		t.Fatal("certificate permissions")
	}
}

// The real APK, unmodified, scans a QR addressed to the emulator's built-in
// host alias. For the test only, the actual TLS listener is restricted to loopback.
func TestLocalPhoneLive(t *testing.T) {
	lab := os.Getenv("MATHBANK_LAN_TEST")
	if lab == "" {
		t.Skip("interactive isolated test")
	}
	fixture, err := filepath.EvalSymlinks(os.Getenv("MATHBANK_LINK_FIXTURE"))
	if err != nil || !strings.HasPrefix(fixture, "/private/tmp/mbl.") || !strings.HasSuffix(fixture, "/.system_generated/mobile-link") {
		t.Fatal("isolated directory required")
	}
	lib := NewLibrary(fixture)
	if !lib.Ready() {
		t.Fatal("desktop missing")
	}
	root := t.TempDir()
	store, err := access.Open(root)
	if err != nil {
		t.Fatal(err)
	}
	host, addr, _ := localHost(t, root, store, lib)
	quit := make(chan struct{}, 1)
	ln, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	admin := &Admin{Store: store, Library: lib, Address: ln.Addr().String(), Secret: access.RandomHex(32), Stop: func() {
		select {
		case quit <- struct{}{}:
		default:
		}
	}}
	_, port, _ := net.SplitHostPort(addr)
	admin.Select("lan", host, "10.0.2.2:"+port)
	admin.Window(true)
	png, e := base64.StdEncoding.DecodeString(admin.networkState().QR)
	if e != nil || !bytes.HasPrefix(png, []byte("\x89PNG")) {
		t.Fatal("QR missing")
	}
	if e := os.WriteFile(filepath.Join(lab, "qr.png"), png, 0600); e != nil {
		t.Fatal(e)
	}
	server := &http.Server{Handler: admin.Handler()}
	go server.Serve(ln)
	defer server.Close()
	cfg, _ := json.Marshal(map[string]any{"host": "mb-desk.mobile-test.ts.net", "admin": "http://" + admin.Address + "/#" + admin.Secret, "pid": os.Getpid(), "port": port})
	fn := filepath.Join(lab, "runtime.json")
	if e := os.WriteFile(fn, cfg, 0600); e != nil {
		t.Fatal(e)
	}
	defer os.Remove(fn)
	t.Logf("LAN lab %d", os.Getpid())
	select {
	case <-quit:
	case <-time.After(120 * time.Minute):
	}
}

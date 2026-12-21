//go:build linklab

package mobile

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"mathbank.local/link/internal/access"
	"mathbank.local/link/internal/probe"
	"mathbank.local/link/internal/tail"
	"tailscale.com/net/netns"
	"tailscale.com/tailcfg"
	"tailscale.com/tstest/integration"
	"tailscale.com/tstest/integration/testcontrol"
	"tailscale.com/types/logger"
)

const labHost = "mb-desk.mobile-test.ts.net"

func ok[T any](v T, err error) T {
	if err != nil {
		panic(err)
	}
	return v
}
func testCert() *tls.Config {
	key := ok(ecdsa.GenerateKey(elliptic.P256(), rand.Reader))
	cert := &x509.Certificate{SerialNumber: big.NewInt(42), DNSNames: []string{labHost}, NotBefore: time.Now().Add(-time.Minute), NotAfter: time.Now().Add(4 * time.Hour), KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth}}
	der := ok(x509.CreateCertificate(rand.Reader, cert, cert, key.Public(), key))
	labRoot = base64.StdEncoding.EncodeToString(der)
	return &tls.Config{Certificates: []tls.Certificate{{Certificate: [][]byte{der}, PrivateKey: key}}, MinVersion: tls.VersionTLS12}
}
func get(t *testing.T, op, id string, data []byte) map[string]any {
	t.Helper()
	raw := Call(labHost, op, id, data)
	var value map[string]any
	if err := json.Unmarshal([]byte(raw), &value); err != nil {
		t.Fatal(err)
	}
	return value
}
func TestOverlay(t *testing.T) {
	for _, k := range []string{"TS_AUTH_KEY", "TS_AUTHKEY", "TS_CLIENT_ID", "TS_CLIENT_SECRET", "TS_ID_TOKEN", "TSNET_FORCE_LOGIN"} {
		t.Setenv(k, "")
	}
	netns.SetEnabled(false)
	defer netns.SetEnabled(true)
	derp := integration.RunDERPAndSTUN(t, logger.Discard, "127.0.0.1")
	ctrl := &testcontrol.Server{DERPMap: derp, DNSConfig: &tailcfg.DNSConfig{Proxied: true}, MagicDNSDomain: "mobile-test.ts.net", Logf: logger.Discard}
	ctrl.HTTPTestServer = httptest.NewUnstartedServer(ctrl)
	ctrl.HTTPTestServer.Start()
	defer ctrl.HTTPTestServer.Close()
	labPort = strings.TrimPrefix(ctrl.HTTPTestServer.URL, "http://127.0.0.1:")
	ctx, cancel := context.WithTimeout(context.Background(), 45*time.Second)
	defer cancel()
	s := ok(tail.New(t.TempDir(), "mb-desk"))
	s.ControlURL = ctrl.HTTPTestServer.URL
	defer s.Close()
	if _, e := s.Up(ctx); e != nil {
		t.Fatal(e)
	}
	local := ok(s.LocalClient())
	store := ok(access.Open(t.TempDir()))
	phone := probe.Phone{Store: store, Host: labHost, Identify: probe.IdentifyPeer(local)}
	if fixture := os.Getenv("MATHBANK_LINK_FIXTURE"); fixture != "" {
		root := ok(filepath.EvalSymlinks(fixture))
		if !strings.HasPrefix(root, "/private/tmp/mbl.") || !strings.HasSuffix(root, "/.system_generated/mobile-link") {
			t.Fatal("expected isolated desktop fixture")
		}
		phone.Library = probe.NewLibrary(root)
		if !phone.Library.Ready() {
			t.Fatal("test library not ready")
		}
	}
	listener := ok(s.Listen("tcp", ":443"))
	var h2 atomic.Int32
	handler := phone.Handler()
	srv := &http.Server{Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.ProtoMajor == 2 {
			h2.Add(1)
		}
		handler.ServeHTTP(w, r)
	}), ReadHeaderTimeout: time.Minute, TLSConfig: testCert()}
	go srv.ServeTLS(listener, "", "")
	defer srv.Close()
	dir := t.TempDir()
	if r := Start(dir, "embedded"); strings.Contains(r, "error") {
		t.Fatal(r)
	}
	defer Stop()
	n := current()
	if _, e := n.server.Up(ctx); e != nil {
		t.Fatal(e)
	}
	for {
		if ctx.Err() != nil {
			t.Fatal("node discovery timeout")
		}
		st, err := n.local.Status(ctx)
		if err == nil && len(st.Peer) > 0 {
			break
		}
		time.Sleep(50 * time.Millisecond)
	}
	t.Log("two private nodes joined isolated control")
	if r := get(t, "question", "", nil); r["error"] != "unpaired" {
		t.Fatal("preapproval", r["error"])
	}
	store.Window(true)
	r := get(t, "pair", "", nil)
	if r["state"] != "pending" {
		t.Fatal("pairing", r)
	}
	req := store.Snapshot().Pending[0]
	if req.Code != r["code"] || req.Name != "mb-mobile" {
		t.Fatal(req)
	}
	if e := store.Decide("allow", req.ID); e != nil {
		t.Fatal(e)
	}
	before := h2.Load()
	replies := make(chan string, 4)
	for range 4 {
		go func() { replies <- Call(labHost, "status", "", nil) }()
	}
	for range 4 {
		if !strings.Contains(<-replies, `"state":"ready"`) {
			t.Fatal("parallel heartbeat failed")
		}
	}
	if h2.Load()-before != 4 {
		t.Fatal("private requests did not negotiate HTTP/2")
	}
	result := get(t, "question", "", nil)
	if result["picture"] == nil {
		t.Fatal(result)
	}
	png := ok(base64.StdEncoding.DecodeString(result["picture"].(string)))
	h := fmt.Sprintf("%x", sha256.Sum256(png))
	if h != result["sha256"] {
		t.Fatal("corrupt sample")
	}
	id := access.RandomHex(16)
	for i := 0; i < 2; i++ {
		if get(t, "upload", id, png)["sha256"] != h {
			t.Fatal("upload")
		}
	}
	if get(t, "receipt", id, nil)["sha256"] != h {
		t.Fatal("receipt")
	}
	t.Logf("verified %d bytes in both directions, route %s", len(png), get(t, "status", "", nil)["route"])
	if e := store.Decide("revoke", req.ID); e != nil {
		t.Fatal(e)
	}
	if get(t, "receipt", id, nil)["error"] != "unpaired" {
		t.Fatal("revoke")
	}
	// Model the same hostname being assigned to another private node.
	// Only the isolated test app's trust file is changed here.
	n.client.CloseIdleConnections()
	if err := os.WriteFile(n.file(labHost, "peer"), []byte("retired-isolated-node"), 0600); err != nil {
		t.Fatal(err)
	}
	if got := get(t, "status", "", nil)["error"]; got != "changed" {
		t.Fatalf("expected peer-change stop, got %v", got)
	}
	if Forget(labHost) != "{}" {
		t.Fatal("explicit reset failed")
	}
	if got := get(t, "status", "", nil)["state"]; got != "idle" {
		t.Fatal("new device was not required to pair", got)
	}
	store.Window(false)
	if path := os.Getenv("MATHBANK_LINK_LAB"); path != "" {
		live(t, path, store, int(derp.Regions[1].Nodes[0].DERPPort), phone.Library)
	}
}

func live(t *testing.T, path string, store *access.Store, derp int, library *probe.Library) {
	quit := make(chan struct{}, 1)
	adminLn := ok(net.Listen("tcp4", "127.0.0.1:0"))
	admin := &probe.Admin{Store: store, Library: library, Address: adminLn.Addr().String(), Secret: access.RandomHex(32), Stop: func() {
		select {
		case quit <- struct{}{}:
		default:
		}
	}}
	admin.Update("ready", labHost, "")
	httpSrv := &http.Server{Handler: admin.Handler()}
	go httpSrv.Serve(adminLn)
	defer httpSrv.Close()
	// Browser harness accepts CONNECT only to this lab's single TLS listener.
	web := ok(net.Listen("tcp4", "127.0.0.1:0"))
	defer web.Close()
	n := current()
	browser := &http.Server{ReadHeaderTimeout: 5 * time.Second, Handler: http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "CONNECT" || r.Host != labHost+":443" {
			http.Error(w, "no", 403)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 15*time.Second)
		defer cancel()
		dst, e := n.dial(ctx, "tcp", labHost+":443")
		if e != nil {
			http.Error(w, "unavailable", 503)
			return
		}
		defer dst.Close()
		src, buf, e := w.(http.Hijacker).Hijack()
		if e != nil {
			return
		}
		defer src.Close()
		io.WriteString(src, "HTTP/1.1 200 Connection Established\r\n\r\n")
		go func() { _, _ = io.Copy(dst, buf); dst.Close() }()
		_, _ = io.Copy(src, dst)
	})}
	go browser.Serve(web)
	defer browser.Close()
	cfg := map[string]any{"port": labPort, "derp": derp, "root": labRoot, "host": labHost, "admin": "http://" + admin.Address + "/#" + admin.Secret, "web": web.Addr().String(), "pid": os.Getpid()}
	file := filepath.Join(path, "runtime.json")
	if e := os.WriteFile(file, ok(json.Marshal(cfg)), 0600); e != nil {
		t.Fatal(e)
	}
	defer os.Remove(file)
	t.Logf("live test overlay ready, PID %d", os.Getpid())
	select {
	case <-quit:
	case <-time.After(150 * time.Minute):
	}
}

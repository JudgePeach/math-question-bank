package probe

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"mathbank.local/link/internal/access"
)

const hostname = "desk.example.ts.net"
const apiHost = "https://" + hostname

var phoneKey = strings.Repeat("5", 64)
var stub = access.Identity{Node: "node-1", User: "1000", OS: "ios", Name: "Phone", Account: "test", Route: "direct"}

func newPhone(t *testing.T) (*access.Store, http.Handler) {
	t.Helper()
	s, err := access.Open(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	return s, Phone{Store: s, Host: hostname, Identify: func(context.Context, string) (access.Identity, error) { return stub, nil }}.Handler()
}
func do(h http.Handler, verb, path, key string, data io.Reader, headers ...string) *httptest.ResponseRecorder {
	w := httptest.NewRecorder()
	r := httptest.NewRequest(verb, apiHost+path, data)
	r.Header.Set("X-MathBank-Link", "1")
	if key != "" {
		r.Header.Set("X-Link-Device", key)
	}
	for i := 0; i < len(headers); i += 2 {
		r.Header.Set(headers[i], headers[i+1])
	}
	h.ServeHTTP(w, r)
	return w
}
func authorize(t *testing.T, s *access.Store, h http.Handler) string {
	t.Helper()
	s.Window(true)
	if w := do(h, "POST", "/v1/pair", phoneKey, nil); w.Code != 200 {
		t.Fatal(w.Code)
	}
	item := s.Snapshot().Pending[0]
	if e := s.Decide("allow", item.ID); e != nil {
		t.Fatal(e)
	}
	return item.ID
}
func TestOnlyExpectedRoutes(t *testing.T) {
	s, h := newPhone(t)
	authorize(t, s, h)
	for _, path := range []string{"/api/questions", "/api/shutdown", "/api/settings", "/api/heartbeat", "/static/uploads/example.png", "/admin/status", "/admin/allow", "/v1/paper", "/v1/question/other", "/healthz", "/v1/receipt/foo/bar"} {
		if w := do(h, "GET", path, phoneKey, nil); w.Code != 404 {
			t.Errorf("%s got %d", path, w.Code)
		}
	}
	for _, file := range []string{"/", "/app.js", "/ui.css", "/about.js", "/about.css", "/licenses.json", "/bank.css", "/bank.js", "/fold.css", "/fold.js", "/crop.js", "/crop.css", "/logo.png"} {
		w := do(h, "GET", file, "", nil)
		if w.Code != 200 || w.Body.Len() < 32 || w.Header().Get("Cache-Control") != "no-store" || w.Header().Get("Content-Security-Policy") == "" || len(w.Result().Cookies()) != 0 {
			t.Error(file)
		}
		if bytes.Contains(w.Body.Bytes(), []byte("__localToken")) || bytes.Contains(w.Body.Bytes(), []byte("/admin/")) {
			t.Error("leaked local resources")
		}
	}
	if w := do(h, "GET", "/v1/question", "", nil, "X-Forwarded-For", "100.0.0.5", "Tailscale-User-Login", "test"); w.Code != 403 {
		t.Fatal(w.Code)
	}
	if w := do(h, "GET", "/v1/status", phoneKey, nil, "Origin", "https://example.com"); w.Code != 403 {
		t.Fatal(w.Code)
	}
	if w := do(h, "GET", "/v1/status", phoneKey, nil, "X-MathBank-Link", ""); w.Code != 403 {
		t.Fatal(w.Code)
	}
	for _, base := range []string{"http://" + hostname, "https://other.example.ts.net"} {
		r := httptest.NewRequest("GET", base+"/", nil)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		if w.Code != 403 {
			t.Fatal(w.Code)
		}
	}
	reject := Phone{Store: s, Host: hostname, Identify: func(context.Context, string) (access.Identity, error) {
		return access.Identity{}, fmt.Errorf("unverified")
	}}.Handler()
	if w := do(reject, "GET", "/v1/question", phoneKey, nil); w.Code != 403 {
		t.Fatal(w.Code)
	}
}
func TestBrowserBinding(t *testing.T) {
	s, h := newPhone(t)
	if w := do(h, "POST", "/v1/pair", "", nil); w.Code != 403 {
		t.Fatal(w.Code)
	}
	s.Window(true)
	w := do(h, "POST", "/v1/pair", "", nil, "Origin", apiHost)
	if w.Code != 200 {
		t.Fatal(w.Code)
	}
	cookies := w.Result().Cookies()
	if len(cookies) != 1 || !cookies[0].Secure || !cookies[0].HttpOnly || cookies[0].SameSite != http.SameSiteStrictMode || cookies[0].Path != "/" || cookies[0].Domain != "" {
		t.Fatal("incorrect cookie")
	}
	s.Decide("allow", s.Snapshot().Pending[0].ID)
	if do(h, "GET", "/v1/question", "", nil).Code != 403 {
		t.Fatal("missing browser token")
	}
	if do(h, "GET", "/v1/question", "", nil, "Cookie", browserCookie+"="+cookies[0].Value).Code != 200 {
		t.Fatal("lost browser pair")
	}
}
func TestFileScope(t *testing.T) {
	dir := t.TempDir()
	s, _ := access.Open(dir)
	h := Phone{Store: s, Host: hostname, Identify: func(context.Context, string) (access.Identity, error) { return stub, nil }}.Handler()
	id := access.RandomHex(16)
	png := Sample()["picture"].([]byte)
	path := "/v1/upload/" + id
	if w := do(h, "POST", path, phoneKey, bytes.NewReader(png)); w.Code != 403 {
		t.Fatal(w.Code)
	}
	authorize(t, s, h)
	for _, bad := range [][]byte{png[:200], []byte("fake"), nil, append(png, make([]byte, 2<<20)...)} {
		if w := do(h, "POST", path, phoneKey, bytes.NewReader(bad)); w.Code != 400 && w.Code != 413 {
			t.Fatal(w.Code)
		}
	}
	if w := do(h, "GET", "/v1/receipt/"+id, phoneKey, nil); w.Code != 404 {
		t.Fatal("rejected upload with receipt")
	}
	var receipt []byte
	for range 2 {
		w := do(h, "POST", path, phoneKey, bytes.NewReader(png))
		if w.Code != 200 {
			t.Fatal(w.Code)
		}
		if receipt != nil && !bytes.Equal(receipt, w.Body.Bytes()) {
			t.Fatal("retry changed")
		}
		receipt = w.Body.Bytes()
	}
	first := do(h, "GET", "/v1/receipt/"+id, phoneKey, nil)
	if !bytes.Equal(receipt, first.Body.Bytes()) {
		t.Fatal("replay changed")
	}
	var got access.Receipt
	if json.Unmarshal(receipt, &got) != nil || got.Size != len(png) || got.Width != 1080 || got.Height != 526 {
		t.Fatal("bad size")
	}
	entries, e := os.ReadDir(dir)
	if e != nil || len(entries) != 1 || entries[0].Name() != "paired-devices.json" {
		t.Fatal("raw upload retained")
	}
	disk, _ := os.ReadFile(filepath.Join(dir, entries[0].Name()))
	if bytes.Contains(disk, png[:8]) || len(disk) > 1500 {
		t.Fatal("not metadata only")
	}
}
func TestRevokeInFlight(t *testing.T) {
	s, h := newPhone(t)
	device := authorize(t, s, h)
	reader, writer := io.Pipe()
	id := access.RandomHex(16)
	done := make(chan int, 1)
	go func() { done <- do(h, "POST", "/v1/upload/"+id, phoneKey, reader).Code }()
	png := Sample()["picture"].([]byte)
	if _, err := writer.Write(png[:128]); err != nil {
		t.Fatal(err)
	}
	if err := s.Decide("revoke", device); err != nil {
		t.Fatal(err)
	}
	newID := authorize(t, s, h)
	writer.Write(png[128:])
	writer.Close()
	if code := <-done; code != 403 {
		t.Fatal(code)
	}
	if dev := s.Snapshot().Devices[0]; dev.ID != newID || dev.Last != nil {
		t.Fatal("revoked upload crossed into the new approval")
	}
}
func TestAdminOnly(t *testing.T) {
	s, _ := newPhone(t)
	secret := access.RandomHex(32)
	stopped := false
	a := &Admin{Store: s, Address: "127.0.0.1:3001", Secret: secret, Stop: func() { stopped = true }}
	h := a.Handler()
	send := func(key, origin, path, remote string) int {
		r := httptest.NewRequest("POST", "http://"+a.Address+"/admin/"+path, strings.NewReader("{}"))
		r.Header.Set("X-Link-Admin", key)
		r.Header.Set("Origin", origin)
		r.RemoteAddr = remote
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		return w.Code
	}
	local := "127.0.0.1:1000"
	if send("", "", "open", local) != 403 || send(secret, "https://other", "open", local) != 403 || send(secret, "", "open", "100.75.12.3:1000") != 403 || send(secret, "", "open", local) != 409 {
		t.Fatal("owner check")
	}
	a.Update("ready", hostname, "")
	if send(secret, "", "open", local) != 200 || s.Snapshot().Until == 0 {
		t.Fatal("failed to enable pairing")
	}
	if send(secret, "", "stop", local) != 200 || !stopped {
		t.Fatal("failed to quit")
	}
}

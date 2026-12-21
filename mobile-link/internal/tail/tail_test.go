package tail

import (
	"tailscale.com/ipn/ipnstate"
	"testing"
)

func TestHost(t *testing.T) {
	if Host(" https://MB-Desk.foo-1.ts.net/ ") != "mb-desk.foo-1.ts.net" {
		t.Fatal("QR origin rejected")
	}
	for _, v := range []string{"http://a.b.ts.net", "https://a.b.ts.net:443", "a.b.ts.net/other", "a.b.ts.net?token=x", "a.b.ts.net#admin", "a.b.ts.net.other", "127.0.0.1", "-bad.a.ts.net", "https://a@b.c.ts.net", "file:///a.b.ts.net", "a.b.ts.net//", "a.b.ts.net%0d", "a.b.ts.net\\a"} {
		if Host(v) != "" {
			t.Errorf("not a supported private origin: %q", v)
		}
	}
}
func TestLogin(t *testing.T) {
	if LoginURL("https://login.tailscale.com/a/test") == "" {
		t.Fatal("missing login")
	}
	for _, v := range []string{"http://login.tailscale.com", "https://login.tailscale.com.test", "https://login.tailscale.com@somewhere", "javascript:bad", "https://foo@controlplane.tailscale.com"} {
		if LoginURL(v) != "" {
			t.Error(v)
		}
	}
}
func TestPath(t *testing.T) {
	if Route(nil) != "unknown" || Route(&ipnstate.PeerStatus{Relay: "home", CurAddr: "a"}) != "direct" || Route(&ipnstate.PeerStatus{Relay: "home", PeerRelay: "peer"}) != "peer" || Route(&ipnstate.PeerStatus{Relay: "home"}) != "derp" {
		t.Fatal("path classification")
	}
}

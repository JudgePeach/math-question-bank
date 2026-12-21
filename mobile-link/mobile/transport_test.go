package mobile

import (
	"os"
	"strings"
	"tailscale.com/ipn/ipnstate"
	"testing"
)

func TestOnlyPrivateCalls(t *testing.T) {
	if Call("host", "upload", "", nil) != failed("offline") {
		t.Fatal("unexpected session")
	}
	root := t.TempDir()
	if Start(root, "wrong") != failed("mode") {
		t.Fatal("unexpected mode")
	}
	Start(root, "system")
	defer Stop()
	for _, op := range []string{"settings", "logout", "/v1/../../api", "https://example.com", "upload", "receipt"} {
		if r := Call("desk.abc.ts.net", op, "wrong", nil); r != failed("request") {
			t.Fatal(op, r)
		}
	}
	if r := Call("desk.abc.ts.net", "upload", strings.Repeat("a", 32), make([]byte, (2<<20)+1)); r != failed("size") {
		t.Fatal(r)
	}
	if r := Call("localhost", "status", "", nil); r != failed("host") {
		t.Fatal(r)
	}
	entries, _ := os.ReadDir(root)
	if len(entries) > 0 {
		t.Fatal("unexpected state")
	}
}
func TestDeviceKeyIsolation(t *testing.T) {
	n := &node{root: t.TempDir(), mode: "system"}
	a, err := n.deviceKey("a")
	if err != nil {
		t.Fatal(err)
	}
	b, _ := n.deviceKey("b")
	aa, _ := n.deviceKey("a")
	n.mode = "embedded"
	other, _ := n.deviceKey("a")
	if a == b || a != aa || a == other || len(a) != 64 {
		t.Fatal("improper scoping")
	}
}

func TestPeerContinuity(t *testing.T) {
	const h = "desk.abc.ts.net"
	Start(t.TempDir(), "system")
	defer Stop()
	n := current()
	p := &ipnstate.PeerStatus{ID: "old", UserID: 1}
	if err := n.checkPeer(h, p); err != nil {
		t.Fatal(err)
	}
	initial, _ := n.deviceKey(h)
	p.Relay = "new-region"
	if err := n.checkPeer(h, p); err != nil {
		t.Fatal("a path change is not an identity change")
	}
	p.UserID = 2
	if err := n.checkPeer(h, p); err != errChanged {
		t.Fatal("new owner inherited trust")
	}
	p.UserID = 1
	p.ID = "new"
	if err := n.checkPeer(h, p); err != errChanged {
		t.Fatal("replacement inherited trust")
	}
	if Forget("../../other") != failed("host") {
		t.Fatal("unexpected host")
	}
	if err := n.checkPeer(h, p); err != errChanged {
		t.Fatal("silent trust reset")
	}
	if Forget(h) != "{}" {
		t.Fatal("forget")
	}
	if err := n.checkPeer(h, p); err != nil {
		t.Fatal(err)
	}
	if key, e := n.deviceKey(h); e != nil || key == initial {
		t.Fatal("old credential reused")
	}
}

func TestLocalModeDoesNotCreateTailnet(t *testing.T) {
	root := t.TempDir()
	defer Stop()
	if r := Start(root, "lan"); strings.Contains(r, "error") {
		t.Fatal(r)
	}
	if current().server != nil || current().local != nil {
		t.Fatal("LAN started a private node")
	}
	if r := ScanLAN("https://a.b.ts.net"); r != failed("badQR") {
		t.Fatal("wrong QR was accepted")
	}
	if lenFiles, e := os.ReadDir(root); e != nil || len(lenFiles) != 0 {
		t.Fatal("unexpected client state for unpaired LAN")
	}
}

func TestWarmupRequiresAnExistingNodeAndOwner(t *testing.T) {
	const host = "desk.abc.ts.net"
	n := &node{root: t.TempDir(), mode: "embedded"}
	p := &ipnstate.PeerStatus{ID: "registered", UserID: 3}
	if err := n.matchPeer(host, p, false); err != errPeer {
		t.Fatal("unconfirmed desktop accepted")
	}
	if entries, err := os.ReadDir(n.root); err != nil || len(entries) != 0 {
		t.Fatal("preparation wrote pairing material")
	}
	if n.checkPeer(host, p) != nil || n.matchPeer(host, p, false) != nil {
		t.Fatal("verified peer not recognized")
	}
	p.UserID++
	if n.matchPeer(host, p, false) != errChanged {
		t.Fatal("owner changed")
	}
	p.UserID--
	p.ID = "replacement"
	if n.matchPeer(host, p, false) != errChanged {
		t.Fatal("node changed")
	}
	if n.matchPeer("another.abc.ts.net", p, false) != errPeer {
		t.Fatal("unexpected peer")
	}
	if entries, err := os.ReadDir(n.root); err != nil || len(entries) != 1 {
		t.Fatal("preparation should only have read the one pinned peer")
	}
}

func TestWarmupDoesNotStartAnyTransport(t *testing.T) {
	Stop()
	WarmLastPeer("desk.abc.ts.net")
	if current() != nil {
		t.Fatal("started a node")
	}
	defer Stop()
	for _, mode := range []string{"lan", "system"} {
		root := t.TempDir()
		Start(root, mode)
		WarmLastPeer("desk.abc.ts.net")
		if current().cancelWarm != nil {
			t.Fatal("unexpected private network discovery in", mode)
		}
	}
}

package lan

import (
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestMalformedAndExpired(t *testing.T) {
	root := t.TempDir()
	server, err := NewHost(root)
	if err != nil {
		t.Fatal(err)
	}
	raw := server.Open("192.168.0.9:21871")
	target, e := Parse(raw)
	if e != nil {
		t.Fatal(e)
	}
	for _, v := range []string{"", raw + "|x", raw + "?", strings.Replace(raw, "192.168.0.9", "127.0.0.1", 1), strings.Replace(raw, "21871", "80", 1), strings.Replace(raw, "192.168.0.9", "host.example.org", 1)} {
		if _, e := Parse(v); e == nil {
			t.Fatal("accepted malformed QR")
		}
	}
	if tdir := t.TempDir(); target.Save(tdir) != nil {
		t.Fatal("save")
	} else {
		b, _ := os.ReadFile(filepath.Join(tdir, "lan-last.json"))
		if strings.Contains(string(b), target.Invite) {
			t.Fatal("saved a one-use value")
		}
	}
	server.expires = time.Now().Add(-time.Second)
	if server.Invited(target.Invite, true) {
		t.Fatal("accepted expired invite")
	}
}
func TestSubnets(t *testing.T) {
	a := Address{IP: "127.0.0.1", Prefix: netip.MustParsePrefix("127.0.0.0/8")}
	ln, e := a.Listen("0")
	if e != nil {
		t.Fatal(e)
	}
	defer ln.Close()
	conn, e := net.Dial("tcp4", ln.Addr().String())
	if e != nil {
		t.Fatal(e)
	}
	defer conn.Close()
	c, e := ln.Accept()
	if e != nil {
		t.Fatal(e)
	}
	c.Close()
}

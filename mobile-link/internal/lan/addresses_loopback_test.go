//go:build mb_loopback && mb_component

package lan

import (
	"net/netip"
	"testing"
)

func TestFixtureCannotChooseAPhysicalAdapter(t *testing.T) {
	t.Setenv("MB_LINK_WIFI", "en0")
	addresses := Addresses()
	if len(addresses) != 1 || addresses[0].IP != "127.0.0.1" || addresses[0].Prefix != netip.MustParsePrefix("127.0.0.1/32") {
		t.Fatal("fixture can only listen on loopback")
	}
	ln, err := addresses[0].Listen("0")
	if err != nil {
		t.Fatal(err)
	}
	defer ln.Close()
	bound, err := netip.ParseAddrPort(ln.Addr().String())
	if err != nil || !bound.Addr().IsLoopback() {
		t.Fatal("unexpected listener")
	}
}

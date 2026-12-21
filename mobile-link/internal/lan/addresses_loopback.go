//go:build mb_loopback && mb_component

package lan

import "net/netip"

// Only the disposable desktop test build has this adapter. The normal
// discovery and this test source are mutually exclusive, even on a Mac
// with multiple real network interfaces.
func Addresses() []Address {
	return []Address{{
		Iface: "mb-qa-loopback", Label: "本机回环", IP: "127.0.0.1",
		Prefix: netip.MustParsePrefix("127.0.0.1/32"),
	}}
}

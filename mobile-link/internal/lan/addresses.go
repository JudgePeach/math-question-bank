//go:build !mb_loopback

package lan

import (
	"net"
	"net/netip"
	"os"
	"sort"
)

func Addresses() []Address {
	list, _ := net.Interfaces()
	result := []Address{}
	for _, intf := range list {
		if intf.Flags&net.FlagUp == 0 || intf.Flags&(net.FlagLoopback|net.FlagPointToPoint) != 0 || !eligible(intf) {
			continue
		}
		addrs, _ := intf.Addrs()
		for _, a := range addrs {
			p, e := netip.ParsePrefix(a.String())
			if e != nil || !p.Addr().Is4() || !p.Addr().IsGlobalUnicast() || p.Bits() < 8 || p.Bits() > 30 {
				continue
			}
			label := intf.Name
			if intf.Name == os.Getenv("MB_LINK_WIFI") {
				label = "Wi-Fi"
			}
			result = append(result, Address{Iface: intf.Name, Label: label, IP: p.Addr().String(), Prefix: p.Masked()})
		}
	}
	sort.Slice(result, func(i, j int) bool {
		if result[i].Label == "Wi-Fi" && result[j].Label != "Wi-Fi" {
			return true
		}
		if result[j].Label == "Wi-Fi" && result[i].Label != "Wi-Fi" {
			return false
		}
		return result[i].Iface < result[j].Iface
	})
	return result
}

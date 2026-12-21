package lan

import (
	"golang.org/x/sys/windows"
	"net"
)

// Windows adapter names are localized and renameable. Match the interface
// type instead, without treating tunnel/point-to-point devices as Wi-Fi.
func eligible(intf net.Interface) bool {
	row := windows.MibIfRow2{InterfaceIndex: uint32(intf.Index)}
	if windows.GetIfEntry2Ex(0, &row) != nil {
		return false
	}
	return row.Type == windows.IF_TYPE_ETHERNET_CSMACD || row.Type == windows.IF_TYPE_IEEE80211
}

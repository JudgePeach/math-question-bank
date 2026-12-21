package mobile

import (
	"encoding/json"
	"net"
	"sync/atomic"
	"tailscale.com/net/netmon"
)

type androidNetwork struct {
	Name                    string
	Index, MTU              int
	Addresses               []string
	Up, Loopback, Multicast bool
}

var snapshot atomic.Pointer[[]netmon.Interface]

func init() {
	// Android disallows direct netlink interface enumeration by regular apps.
	// Java obtains the network snapshot via NetworkInterface and ConnectivityManager.
	netmon.RegisterInterfaceGetter(func() ([]netmon.Interface, error) {
		if list := snapshot.Load(); list != nil {
			return *list, nil
		}
		return []netmon.Interface{}, nil
	})
}

// NetworkChanged is called for the initial snapshot and default network transitions.
func NetworkChanged(data, active, gateway string) {
	var rows []androidNetwork
	if json.Unmarshal([]byte(data), &rows) != nil {
		return
	}
	out := make([]netmon.Interface, 0, len(rows))
	for _, r := range rows {
		ni := &net.Interface{Index: r.Index, Name: r.Name, MTU: r.MTU}
		if r.Up {
			ni.Flags |= net.FlagUp | net.FlagRunning
		}
		if r.Loopback {
			ni.Flags |= net.FlagLoopback
		}
		if r.Multicast {
			ni.Flags |= net.FlagMulticast
		}
		addrs := []net.Addr{}
		for _, s := range r.Addresses {
			ip, prefix, err := net.ParseCIDR(s)
			if err == nil {
				prefix.IP = ip
				addrs = append(addrs, prefix)
			}
		}
		out = append(out, netmon.Interface{Interface: ni, AltAddrs: addrs})
	}
	snapshot.Store(&out)
	netmon.UpdateLastKnownDefaultRouteInterface(active)
	netmon.UpdateLastKnownDefaultGateway(gateway)
	state.Lock()
	defer state.Unlock()
	if n := state.current; n != nil {
		if n.server != nil {
			if mon, ok := n.server.Sys().NetMon.GetOK(); ok {
				mon.InjectEvent()
			}
		}
		// A system Tailscale client can also switch networks. Never cancel
		// an active request or replay it when discarding obsolete sockets.
		n.client.CloseIdleConnections()
	}
}

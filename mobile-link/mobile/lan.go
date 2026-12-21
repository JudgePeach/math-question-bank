package mobile

import (
	"context"
	"errors"
	"net"
	"net/http"
	"net/netip"
	"time"

	"mathbank.local/link/internal/lan"
	"strings"
	"tailscale.com/net/netmon"
)

var errNetwork = errors.New("not on the local network")

// Restrict outbound connections to the actual Wi-Fi or Ethernet link.
// No discovery scan, exit node or Internet fallback.
func localAddress(target netip.Addr) (netip.Addr, bool) {
	rows, e := netmon.GetInterfaceList()
	if e != nil {
		return netip.Addr{}, false
	}
	for _, v := range rows {
		if !v.IsUp() || v.IsLoopback() || !(strings.HasPrefix(v.Name, "wlan") || strings.HasPrefix(v.Name, "eth") || strings.HasPrefix(v.Name, "en") || strings.HasPrefix(v.Name, "ap")) {
			continue
		}
		addrs, _ := v.Addrs()
		for _, address := range addrs {
			p, e := netip.ParsePrefix(address.String())
			if e == nil && p.Bits() >= 8 && p.Bits() <= 30 && p.Addr().Is4() && p.Addr() != target && p.Contains(target) {
				return p.Addr(), true
			}
		}
	}
	return netip.Addr{}, false
}

func (n *node) useLAN(t lan.Target) error {
	tlsConfig, err := t.TLS(n.root)
	if err != nil {
		return err
	}
	name := t.Name()
	tr := &http.Transport{
		ForceAttemptHTTP2: true,
		DialContext: func(ctx context.Context, network, addr string) (net.Conn, error) {
			source, ok := localAddress(t.Address.Addr())
			if addr != name+":443" || !ok {
				return nil, errNetwork
			}
			d := &net.Dialer{Timeout: 6 * time.Second, LocalAddr: net.TCPAddrFromAddrPort(netip.AddrPortFrom(source, 0))}
			return d.DialContext(ctx, "tcp4", t.Address.String())
		},
		TLSClientConfig: tlsConfig, TLSHandshakeTimeout: 8 * time.Second, IdleConnTimeout: 32 * time.Second, MaxConnsPerHost: 4,
	}
	if n.client != nil {
		n.client.CloseIdleConnections()
	}
	n.client = &http.Client{Transport: tr, Timeout: 80 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	n.lan = t
	return nil
}

// ScanLAN is called by the native scanner. The invite is not passed to JavaScript.
func ScanLAN(raw string) string {
	state.Lock()
	defer state.Unlock()
	n := state.current
	if n == nil || n.mode != "lan" {
		return failed("mode")
	}
	t, e := lan.Parse(raw)
	if e != nil {
		return failed("badQR")
	}
	if _, ok := localAddress(t.Address.Addr()); !ok {
		return failed("localOnly")
	}
	if n.useLAN(t) != nil {
		return failed("badQR")
	}
	return packed(map[string]string{"host": t.Name()})
}

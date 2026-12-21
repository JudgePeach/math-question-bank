package probe

import (
	"encoding/base64"

	"github.com/skip2/go-qrcode"
	"mathbank.local/link/internal/lan"
)

type Choice struct {
	Mode  string `json:"mode"`
	IP    string `json:"ip,omitempty"`
	Iface string `json:"iface,omitempty"`
	Port  string `json:"port,omitempty"`
}

func (a *Admin) Select(mode string, host *lan.Host, addr string) {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.lanHost != nil {
		a.lanHost.Close()
	}
	a.Store.Window(false)
	a.lanHost = host
	a.network = Network{Mode: mode, Phase: "starting", Address: addr}
	if host != nil {
		a.network.Phase = "ready"
	}
	if mode == "choose" {
		a.network.Phase = "choose"
	}
}
func (a *Admin) Window(open bool) bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	if open && a.network.Phase != "ready" {
		return false
	}
	if h := a.lanHost; h != nil {
		h.Close()
		a.network.QR = ""
		if open {
			code := h.Open(a.network.Address)
			png, e := qrcode.Encode(code, qrcode.Medium, 650)
			if e != nil {
				h.Close()
				return false
			}
			a.network.QR = base64.StdEncoding.EncodeToString(png)
		}
	}
	a.Store.Window(open)
	return true
}
func (a *Admin) change(mode, ip string) (int, string) {
	if a.Switch == nil {
		return 409, "unsupported"
	}
	choice := Choice{Mode: mode}
	if mode == "lan" {
		for _, v := range lan.Addresses() {
			if v.IP == ip {
				choice.IP = ip
				choice.Iface = v.Iface
				break
			}
		}
		if choice.Iface == "" {
			return 400, "interface"
		}
	} else if mode != "tailscale" && mode != "choose" {
		return 400, "invalid"
	}
	// Retire the previous invitation before the new channel can start. The
	// network supervisor may need time to drain existing HTTPS connections.
	a.mu.Lock()
	defer a.mu.Unlock()
	select {
	case a.Switch <- choice:
		a.Store.Window(false)
		if a.lanHost != nil {
			a.lanHost.Close()
		}
		a.network = Network{Mode: mode, Phase: "starting"}
		return 200, ""
	default:
		return 409, "busy"
	}
}

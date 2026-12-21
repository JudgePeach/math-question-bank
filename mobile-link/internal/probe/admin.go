package probe

import (
	"crypto/subtle"
	"encoding/base64"
	"encoding/json"
	"net"
	"net/http"
	"net/netip"
	"strings"
	"sync"

	"github.com/skip2/go-qrcode"
	"mathbank.local/link/internal/access"
	"mathbank.local/link/internal/lan"
	"mathbank.local/link/internal/tail"
	"mathbank.local/link/web"
)

type Network struct {
	Mode    string        `json:"mode"`
	Choices []lan.Address `json:"choices,omitempty"`
	Scanned bool          `json:"scanned,omitempty"`
	Phase   string        `json:"phase"`
	Address string        `json:"address,omitempty"`
	Login   string        `json:"login,omitempty"`
	QR      string        `json:"qr,omitempty"`
}
type Admin struct {
	Switch  chan Choice
	lanHost *lan.Host
	Library *Library
	Store   *access.Store
	Address string
	Secret  string
	Stop    func()
	mu      sync.Mutex
	network Network
}

func (a *Admin) Update(phase, host, login string) {
	a.mu.Lock()
	defer a.mu.Unlock()
	n := Network{Phase: phase, Login: tail.LoginURL(login), Mode: a.network.Mode}
	if n.Mode == "" {
		n.Mode = "tailscale"
	}
	if phase == "ready" && tail.Host(host) != "" {
		n.Address = "https://" + host
		if a.network.Address == n.Address {
			n.QR = a.network.QR
		} else {
			if data, err := qrcode.Encode(n.Address, qrcode.Medium, 320); err == nil {
				n.QR = base64.StdEncoding.EncodeToString(data)
			}
		}
	}
	a.network = n
}
func (a *Admin) networkState() Network {
	a.mu.Lock()
	defer a.mu.Unlock()
	n := a.network
	if a.Switch != nil {
		n.Choices = lan.Addresses()
	}
	if a.lanHost != nil && !a.lanHost.Opened() && n.QR != "" {
		n.Scanned = true
		n.QR = ""
	}
	return n
}

type Options struct {
	ID    string `json:"id,omitempty"`
	Scope string `json:"scope,omitempty"`
	Mode  string `json:"mode,omitempty"`
	IP    string `json:"ip,omitempty"`
}

type State struct {
	Network
	access.Snapshot
	Library    bool `json:"library"`
	Switchable bool `json:"switchable"`
}

func (a *Admin) State() State {
	snapshot := a.Store.Snapshot()
	for i, d := range snapshot.Devices {
		if a.Library == nil || d.Project != a.Library.Project || !access.ScopeValid(d.Scope) {
			snapshot.Devices[i].Scope = "sample"
		}
		snapshot.Devices[i].Project = ""
	}
	network := a.networkState()
	if snapshot.Until == 0 {
		network.QR = ""
	}
	return State{network, snapshot, a.Library.Ready(), a.Switch != nil}
}

// Both the legacy owner page and the inherited pipe have exactly these controls.
func (a *Admin) Apply(action string, opts Options) (int, string) {
	switch action {
	case "mode":
		return a.change(opts.Mode, opts.IP)
	case "open":
		if !a.Window(true) {
			return 409, "offline"
		}
	case "close":
		a.Window(false)
	case "grant":
		if a.Library == nil || (opts.Scope != "sample" && !a.Library.Ready()) {
			return 409, "desktop"
		}
		if e := a.Store.Grant(opts.ID, a.Library.Project, opts.Scope); e != nil {
			return storeError(e)
		}
	case "allow", "deny", "revoke":
		if e := a.Store.Decide(action, opts.ID); e != nil {
			return storeError(e)
		}
		// A LAN invitation is single-use. Once decided, immediately offer
		// a fresh QR instead of displaying the consumed invitation's timer.
		if action != "revoke" {
			a.mu.Lock()
			if a.lanHost != nil && !a.lanHost.Opened() && len(a.Store.Snapshot().Pending) == 0 {
				a.Store.Window(false)
				a.network.QR = ""
			}
			a.mu.Unlock()
		}
	default:
		return 404, "missing"
	}
	return 200, ""
}

func (a *Admin) Handler() http.Handler {
	page := http.NewServeMux()
	page.HandleFunc("GET /{$}", web.Desk("index.html"))
	page.HandleFunc("GET /ui.css", web.Desk("ui.css"))
	page.HandleFunc("GET /app.js", web.Desk("app.js"))
	page.HandleFunc("GET /logo.png", web.Phone("logo.png"))
	page.HandleFunc("GET /admin/status", func(w http.ResponseWriter, r *http.Request) {
		send(w, 200, a.State())
	})
	page.HandleFunc("POST /admin/{action}", func(w http.ResponseWriter, r *http.Request) {
		var opts Options
		if err := json.NewDecoder(http.MaxBytesReader(w, r.Body, 512)).Decode(&opts); err != nil {
			problem(w, 400, "request")
			return
		}
		action := r.PathValue("action")
		if action == "stop" {
			defer a.Stop()
		} else if status, reason := a.Apply(action, opts); reason != "" {
			problem(w, status, reason)
			return
		}
		send(w, 200, map[string]bool{"ok": true})
	})
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		secured(w)
		addr, _, err := net.SplitHostPort(r.RemoteAddr)
		ip, ipErr := netip.ParseAddr(addr)
		if err != nil || ipErr != nil || !ip.IsLoopback() || r.Host != a.Address || (r.Header.Get("Origin") != "" && r.Header.Get("Origin") != "http://"+a.Address) {
			problem(w, 403, "origin")
			return
		}
		if r.URL.Path != "/" && r.URL.Path != "/logo.png" && r.URL.Path != "/ui.css" && r.URL.Path != "/app.js" {
			got := r.Header.Get("X-Link-Admin")
			if len(a.Secret) < 32 || subtle.ConstantTimeCompare([]byte(got), []byte(a.Secret)) != 1 || !strings.HasPrefix(r.URL.Path, "/admin/") {
				problem(w, 403, "admin")
				return
			}
		}
		page.ServeHTTP(w, r)
	})
}

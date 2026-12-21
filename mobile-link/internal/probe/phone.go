package probe

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"image"
	_ "image/jpeg"
	"io"
	"mathbank.local/link/internal/access"
	"mathbank.local/link/internal/lan"
	"mathbank.local/link/web"
	"net/http"
	"regexp"
	"strings"
	"time"
)

type Identify func(context.Context, string) (access.Identity, error)
type Phone struct {
	LAN      *lan.Host
	Library  *Library
	Store    *access.Store
	Host     string
	Identify Identify
}

var (
	tokenPattern = regexp.MustCompile(`^[0-9a-f]{64}$`)
	idPattern    = regexp.MustCompile(`^[0-9a-f]{32}$`)
	uploads      = make(chan struct{}, 2)
)

const browserCookie = "__Host-MBLink"

func secured(w http.ResponseWriter) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; img-src 'self' data: blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
	w.Header().Set("Referrer-Policy", "no-referrer")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("X-Frame-Options", "DENY")
	w.Header().Set("Cross-Origin-Resource-Policy", "same-origin")
}
func send(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}
func problem(w http.ResponseWriter, code int, msg string) {
	send(w, code, map[string]string{"error": msg})
}
func storeProblem(w http.ResponseWriter, err error) {
	code, msg := storeError(err)
	problem(w, code, msg)
}
func storeError(err error) (int, string) {
	switch err {
	case access.ErrLocked, access.ErrDenied:
		return 403, err.Error()
	case access.ErrConflict:
		return 409, "conflict"
	case access.ErrMissing:
		return 404, "missing"
	case access.ErrTooMany:
		return 429, "busy"
	default:
		return 500, "storage"
	}
}
func token(w http.ResponseWriter, r *http.Request, issue bool) (string, string) {
	if v := r.Header.Get("X-Link-Device"); v != "" {
		if tokenPattern.MatchString(v) {
			return v, "Android"
		}
		return "", ""
	}
	if cookie, e := r.Cookie(browserCookie); e == nil && tokenPattern.MatchString(cookie.Value) {
		return cookie.Value, "Web"
	}
	if !issue {
		return "", "Web"
	}
	v := access.RandomHex(32)
	http.SetCookie(w, &http.Cookie{Name: browserCookie, Value: v, Path: "/", MaxAge: 90 * 86400, HttpOnly: true, Secure: true, SameSite: http.SameSiteStrictMode})
	return v, "Web"
}

func (p Phone) Handler() http.Handler {
	sample := Sample()
	api := http.NewServeMux()
	api.HandleFunc("GET /{$}", web.Phone("index.html"))
	api.HandleFunc("GET /ui.css", web.Phone("ui.css"))
	api.HandleFunc("GET /app.js", web.Phone("app.js"))
	api.HandleFunc("GET /logo.png", web.Phone("logo.png"))
	api.HandleFunc("GET /about.js", web.Phone("about.js"))
	api.HandleFunc("GET /about.css", web.Phone("about.css"))
	api.HandleFunc("GET /licenses.json", web.Phone("licenses.json"))
	api.HandleFunc("GET /bank.js", web.Phone("bank.js"))
	api.HandleFunc("GET /bank.css", web.Phone("bank.css"))
	api.HandleFunc("GET /fold.js", web.Phone("fold.js"))
	api.HandleFunc("GET /fold.css", web.Phone("fold.css"))
	api.HandleFunc("GET /crop.js", web.Phone("crop.js"))
	api.HandleFunc("GET /crop.css", web.Phone("crop.css"))
	api.HandleFunc("GET /math/{asset...}", web.Math)
	handle := func(route string, fn func(http.ResponseWriter, *http.Request, access.Identity, string, string)) {
		api.HandleFunc(route, func(w http.ResponseWriter, r *http.Request) {
			if r.Header.Get("X-MathBank-Link") != "1" {
				problem(w, 403, "request")
				return
			}
			ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
			defer cancel()
			var peer access.Identity
			var err error
			if p.LAN != nil {
				id := lan.PeerID(r.TLS)
				if id == "" || !tokenPattern.MatchString(r.Header.Get("X-Link-Device")) {
					problem(w, 403, "identity")
					return
				}
				peer = access.Identity{Node: "lan:" + id, User: "lan", OS: "Android", Name: "手机 " + id[:6], Account: "局域网", Route: "lan"}
			} else {
				peer, err = p.Identify(ctx, r.RemoteAddr)
			}
			if err != nil || !peer.Valid() {
				problem(w, 403, "identity")
				return
			}
			pair := route == "POST /v1/pair"
			key, client := token(w, r, pair)
			if client == "" {
				problem(w, 403, "request")
				return
			}
			if p.LAN != nil {
				current, _ := p.Store.Status(peer, key, client, false)
				if current.State != "ready" && current.State != "pending" {
					if !p.LAN.Invited(r.Header.Get("X-Link-Invite"), pair) {
						problem(w, 403, "invitation")
						return
					}
				}
			}
			st, err := p.Store.Status(peer, key, client, pair)
			if err != nil {
				storeProblem(w, err)
				return
			}
			if fn == nil {
				var home json.RawMessage
				if st.State == "ready" {
					st.Scope = p.Library.scope(st)
					if !pair && st.Scope != "sample" && r.Header.Get("X-Link-Home") == "1" {
						home = p.firstPage(r.Context(), st)
						latest, e := p.Store.Status(peer, key, client, false)
						if e != nil || latest.Pairing != st.Pairing || p.Library.scope(latest) != st.Scope {
							problem(w, 403, "unpaired")
							return
						}
					}
				}
				answer := struct {
					access.Status
					Protocol int             `json:"protocol"`
					Home     json.RawMessage `json:"home,omitempty"`
				}{st, 1, home}
				if home != nil {
					raw, e := json.Marshal(answer)
					if e == nil && len(raw) <= 4<<20 {
						sendLibrary(w, r, raw)
						return
					}
					answer.Home = nil
				}
				send(w, 200, answer)
				return
			}
			if st.State != "ready" {
				problem(w, 403, "unpaired")
				return
			}
			fn(w, r, peer, key, st.Pairing)
		})
	}
	handle("GET /v1/status", nil)
	handle("POST /v1/pair", nil)
	handle("POST /v1/library", p.libraryRequest)
	handle("GET /v1/question", func(w http.ResponseWriter, _ *http.Request, _ access.Identity, _, _ string) {
		send(w, 200, sample)
	})
	handle("GET /v1/receipt/{id}", func(w http.ResponseWriter, r *http.Request, peer access.Identity, key, pairing string) {
		id := r.PathValue("id")
		if !idPattern.MatchString(id) {
			problem(w, 400, "request")
			return
		}
		rc, err := p.Store.Receipt(peer, key, pairing, id, nil)
		if err != nil {
			storeProblem(w, err)
			return
		}
		send(w, 200, rc)
	})
	handle("POST /v1/upload/{id}", p.upload)
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		secured(w)
		if p.LAN != nil && (r.Header.Get("Origin") != "" || r.Header.Get("X-MathBank-Link") != "1" || !strings.HasPrefix(r.URL.Path, "/v1/")) {
			problem(w, 403, "identity")
			return
		}
		if p.Host == "" || r.Host != p.Host || r.TLS == nil || (r.Header.Get("Origin") != "" && r.Header.Get("Origin") != "https://"+p.Host) {
			problem(w, 403, "origin")
			return
		}
		api.ServeHTTP(w, r)
	})
}

func (p Phone) upload(w http.ResponseWriter, r *http.Request, peer access.Identity, key, pairing string) {
	id := r.PathValue("id")
	if !idPattern.MatchString(id) {
		problem(w, 400, "request")
		return
	}
	select {
	case uploads <- struct{}{}:
		defer func() { <-uploads }()
	default:
		problem(w, 429, "busy")
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 2<<20))
	if err != nil {
		problem(w, 413, "size")
		return
	}
	cfg, format, e := image.DecodeConfig(bytes.NewReader(body))
	if e != nil || (format != "png" && format != "jpeg") || cfg.Width < 1 || cfg.Height < 1 || cfg.Width > 4096 || cfg.Height > 4096 || cfg.Width*cfg.Height > 4_000_000 {
		problem(w, 400, "image")
		return
	}
	if _, _, e = image.Decode(bytes.NewReader(body)); e != nil {
		problem(w, 400, "image")
		return
	}
	rc, e := p.Store.Receipt(peer, key, pairing, id, &access.Receipt{Width: cfg.Width, Height: cfg.Height, Size: len(body), SHA: fmt.Sprintf("%x", sha256.Sum256(body))})
	if e != nil {
		storeProblem(w, e)
		return
	}
	send(w, 200, rc)
}

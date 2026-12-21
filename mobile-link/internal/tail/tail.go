// Package tail owns the private nodes. No host VPN, local API socket, proxy or advertised routes.
package tail

import (
	"context"
	"errors"
	"net/url"
	"os"
	"regexp"
	"strings"

	"tailscale.com/client/local"
	"tailscale.com/ipn/ipnstate"
	"tailscale.com/tsnet"
	"tailscale.com/types/logger"
)

func New(dir, name string) (*tsnet.Server, error) {
	if err := os.MkdirAll(dir, 0700); err != nil {
		return nil, err
	}
	if err := os.Chmod(dir, 0700); err != nil {
		return nil, err
	}
	return &tsnet.Server{Hostname: name, Dir: dir, UserLogf: logger.Discard, Logf: logger.Discard}, nil
}

// A QR code contains only the HTTPS origin. No tunnel parameters or alternate ports.
var privateName = regexp.MustCompile(`^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.ts\.net$`)

func Host(input string) string {
	h := strings.ToLower(strings.TrimSpace(input))
	h = strings.TrimSuffix(strings.TrimPrefix(h, "https://"), "/")
	if !privateName.MatchString(h) {
		return ""
	}
	return h
}

func LoginURL(raw string) string {
	u, e := url.Parse(raw)
	if e != nil || u.Scheme != "https" || u.User != nil || (u.Host != "login.tailscale.com" && u.Host != "controlplane.tailscale.com") {
		return ""
	}
	return u.String()
}

func Read(ctx context.Context, c *local.Client) (*ipnstate.Status, error) {
	if c == nil {
		return nil, errors.New("client unavailable")
	}
	return c.StatusWithoutPeers(ctx)
}
func Route(p *ipnstate.PeerStatus) string {
	if p != nil {
		switch {
		case p.CurAddr != "":
			return "direct"
		case p.PeerRelay != "":
			return "peer"
		case p.Relay != "":
			return "derp"
		}
	}
	return "unknown"
}

// Command desk owns only the selected phone transport. The integrated build uses private pipes.
package main

import (
	"context"
	"crypto/tls"
	"errors"
	"io"
	"log"
	"net/http"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"mathbank.local/link/internal/probe"
	"mathbank.local/link/internal/tail"
	"tailscale.com/client/local"
)

func startTail(ctx context.Context, root string, a *probe.Admin) error {
	store, library := a.Store, a.Library
	s, err := tail.New(filepath.Join(root, "private-node"), "mb-desk")
	if err != nil {
		return errors.New("无法保存私网设备状态。")
	}
	defer s.Close()
	c, err := s.LocalClient()
	if err != nil {
		a.Update("failed", "", "")
		<-ctx.Done()
		return nil
	}
	var online *http.Server
	var fqdn string
	defer func() {
		if online != nil {
			shutdown(online)
		}
	}()
	tick := time.NewTicker(2 * time.Second)
	defer tick.Stop()
	for {
		if ctx.Err() != nil {
			return nil
		}
		q, cancel := context.WithTimeout(ctx, 5*time.Second)
		st, e := tail.Read(q, c)
		cancel()
		switch {
		case e != nil:
			a.Update("retry", "", "")
		case st.BackendState == "NeedsLogin":
			a.Update("login", "", st.AuthURL)
		case st.BackendState == "NeedsMachineAuth":
			a.Update("approval", "", "")
		case st.BackendState != "Running" || st.Self == nil:
			a.Update("starting", "", "")
		case st.CurrentTailnet == nil || !st.CurrentTailnet.MagicDNSEnabled || len(st.CertDomains) == 0:
			a.Update("dns", "", "")
		default:
			host := tail.Host(strings.TrimSuffix(st.Self.DNSName, "."))
			if host == "" || !slices.Contains(st.CertDomains, host) {
				a.Update("dns", "", "")
				break
			}
			if online != nil && fqdn != host {
				shutdown(online)
				online = nil
				store.Window(false)
			}
			if online == nil {
				a.Update("cert", "", "")
				p, cancel := context.WithTimeout(ctx, 90*time.Second)
				_, _, e := c.CertPair(p, host)
				cancel()
				if ctx.Err() != nil {
					return nil
				}
				if e != nil {
					a.Update("cert-error", "", "")
					delay := time.Minute
					if retry, limited := local.RateLimitRetryAfter(e); limited && retry > delay {
						delay = retry
					}
					select {
					case <-ctx.Done():
						return nil
					case <-time.After(delay):
					}
					continue
				}
				// ServeTLS advertises HTTP/2, letting status, text and images
				// share one connection. Keep tsnet's private listener and cert.
				ln, e := s.Listen("tcp", ":443")
				if e != nil {
					a.Update("retry", "", "")
					break
				}
				fqdn = host
				online = server(probe.Phone{Store: store, Host: host, Identify: probe.IdentifyPeer(c), Library: library}.Handler())
				online.TLSConfig = &tls.Config{MinVersion: tls.VersionTLS12, GetCertificate: c.GetCertificate}
				go func(srv *http.Server) {
					if e := srv.ServeTLS(ln, "", ""); e != nil && e != http.ErrServerClosed {
						a.Stop()
					}
				}(online)
			}
			a.Update("ready", host, "")
		}
		select {
		case <-ctx.Done():
			return nil
		case <-tick.C:
		}
	}
}
func server(h http.Handler) *http.Server {
	return &http.Server{Handler: h, ReadHeaderTimeout: 10 * time.Second, ReadTimeout: 45 * time.Second, WriteTimeout: 50 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 16 << 10, ErrorLog: log.New(io.Discard, "", 0)}
}
func shutdown(s *http.Server) {
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	if s.Shutdown(ctx) != nil {
		_ = s.Close()
	}
}

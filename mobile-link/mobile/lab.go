//go:build linklab

package mobile

import (
	"crypto/x509"
	"encoding/base64"
	"net/http"
	"tailscale.com/tsnet"
)

// Only a separate lab build can use a loopback test control server and ephemeral test CA.
var labPort, labRoot string

func configure(s *tsnet.Server, t *http.Transport) {
	s.ControlURL = "http://127.0.0.1:" + labPort
	b, e := base64.StdEncoding.DecodeString(labRoot)
	if e != nil {
		panic("missing lab root")
	}
	crt, e := x509.ParseCertificate(b)
	if e != nil {
		panic("invalid lab root")
	}
	pool := x509.NewCertPool()
	pool.AddCert(crt)
	t.TLSClientConfig.RootCAs = pool
}

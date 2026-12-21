//go:build !linklab

package mobile

import (
	"net/http"
	"tailscale.com/tsnet"
)

func configure(_ *tsnet.Server, _ *http.Transport) {}

//go:build !windows

package lan

import (
	"net"
	"strings"
)

func eligible(intf net.Interface) bool { return strings.HasPrefix(intf.Name, "en") }

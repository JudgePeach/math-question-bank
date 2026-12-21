//go:build !windows

package probe

import (
	"os"
	"syscall"
)

func private(path string, kind os.FileMode) bool {
	f, err := os.Lstat(path)
	if err != nil || f.Mode().Type() != kind || f.Mode().Perm()&0077 != 0 {
		return false
	}
	meta, ok := f.Sys().(*syscall.Stat_t)
	return ok && int(meta.Uid) == os.Geteuid()
}

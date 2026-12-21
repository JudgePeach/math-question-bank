//go:build !windows

package main

import (
	"os"
	"syscall"
)

func acquireLock(file *os.File) bool {
	return syscall.Flock(int(file.Fd()), syscall.LOCK_EX|syscall.LOCK_NB) == nil
}
func privateDirectory(root string, f os.FileInfo) bool {
	meta, ok := f.Sys().(*syscall.Stat_t)
	return ok && int(meta.Uid) == os.Geteuid() && (f.Mode().Perm()&0077 == 0 || os.Chmod(root, 0700) == nil)
}

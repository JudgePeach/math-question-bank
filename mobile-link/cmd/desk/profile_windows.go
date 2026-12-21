package main

import (
	"golang.org/x/sys/windows"
	"os"
)

func acquireLock(f *os.File) bool {
	return windows.LockFileEx(windows.Handle(f.Fd()), windows.LOCKFILE_EXCLUSIVE_LOCK|windows.LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &windows.Overlapped{}) == nil
}

// This directory inherits the user's LocalAppData ACL. Chmod on Windows would
// only manipulate the read-only bit, not restrict access.
func privateDirectory(root string, f os.FileInfo) bool {
	p, e := windows.UTF16PtrFromString(root)
	if e != nil {
		return false
	}
	a, e := windows.GetFileAttributes(p)
	return e == nil && a&windows.FILE_ATTRIBUTE_REPARSE_POINT == 0
}

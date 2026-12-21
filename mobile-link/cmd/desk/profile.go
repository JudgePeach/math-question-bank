package main

import (
	"errors"
	"os"
	"path/filepath"
	"runtime"
)

var errOccupied = errors.New("通信助手已在运行，请切回原窗口。")
var errProfile = errors.New("无法打开本机手机连接目录，已保留原文件。")

// Preserve the existing Mac profile, including its lock, LAN server certificate,
// Tailscale node, saved port and per-device grants. Never copy it into a project.
func profile() (string, *os.File, error) {
	base, err := os.UserConfigDir()
	if runtime.GOOS == "windows" {
		base, err = os.Getenv("LOCALAPPDATA"), nil
	}
	if err != nil || !filepath.IsAbs(base) {
		return "", nil, errProfile
	}
	root := filepath.Join(base, "MathBank Link")
	if os.MkdirAll(root, 0700) != nil {
		return "", nil, errProfile
	}
	f, e := os.Lstat(root)
	if e != nil || !f.IsDir() || f.Mode()&os.ModeSymlink != 0 || !privateDirectory(root, f) {
		return "", nil, errProfile
	}
	for _, name := range []string{"running.lock", "paired-devices.json", "connection.json", "private-node", "lan-mac.json"} {
		file, e := os.Lstat(filepath.Join(root, name))
		if os.IsNotExist(e) {
			continue
		}
		if e != nil || file.Mode()&os.ModeSymlink != 0 || (name == "private-node" && !file.IsDir()) || (name != "private-node" && !file.Mode().IsRegular()) {
			return "", nil, errProfile
		}
	}
	lock, e := os.OpenFile(filepath.Join(root, "running.lock"), os.O_CREATE|os.O_RDWR, 0600)
	if e != nil {
		return "", nil, errProfile
	}
	if !acquireLock(lock) {
		lock.Close()
		return "", nil, errOccupied
	}
	return root, lock, nil
}

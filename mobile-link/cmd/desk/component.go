//go:build mb_component || windows

package main

import (
	"context"
	"mathbank.local/link/internal/access"
	"mathbank.local/link/internal/probe"
	"os"
)

// The packaged binary has no standalone dashboard, management port or shell
// launcher. Parent EOF is also the shutdown signal after a crash.
func main() {
	if len(os.Args) != 2 || os.Args[1] != "--managed" {
		return
	}
	ctx, stop := context.WithCancel(context.Background())
	defer stop()
	bridge := probe.NewBridge(ctx, stop, os.Stdin, os.Stdout)
	library := bridge.Attach()
	if library == nil {
		return
	}
	root, lock, err := profile()
	if err == errOccupied {
		bridge.Ready("occupied")
		return
	}
	if err != nil {
		bridge.Ready("profile")
		return
	}
	defer lock.Close()
	store, err := access.Open(root)
	if err != nil {
		bridge.Ready("profile")
		return
	}
	a := &probe.Admin{Switch: make(chan probe.Choice, 1), Store: store, Stop: stop, Library: library}
	a.Select(preferences(root).Mode, nil, "")
	if !bridge.Ready("") {
		return
	}
	go bridge.Serve(a)
	if err = modes(ctx, root, a); err != nil {
		stop()
	}
}

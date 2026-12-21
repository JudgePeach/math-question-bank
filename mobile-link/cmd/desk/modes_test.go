package main

import (
	"os"
	"path/filepath"
	"testing"

	"mathbank.local/link/internal/probe"
)

func TestNewAndExistingInstalls(t *testing.T) {
	root := t.TempDir()
	if c := preferences(root); c.Mode != "choose" {
		t.Fatal("first run must not initialize a network", c)
	}
	dir := filepath.Join(root, "private-node")
	if e := os.Mkdir(dir, 0700); e != nil {
		t.Fatal(e)
	}
	if e := os.WriteFile(filepath.Join(dir, "tailscaled.state"), []byte("isolated fixture"), 0600); e != nil {
		t.Fatal(e)
	}
	if c := preferences(root); c.Mode != "tailscale" {
		t.Fatal("existing private user lost their last mode", c)
	}
	local := probe.Choice{Mode: "lan", Iface: "en0", IP: "192.168.1.7", Port: "55408"}
	if e := saveChoice(root, local); e != nil {
		t.Fatal(e)
	}
	if c := preferences(root); c != local {
		t.Fatal("LAN selection not remembered", c)
	}
	if e := saveChoice(root, probe.Choice{Mode: "choose"}); e != nil {
		t.Fatal(e)
	}
	if c := preferences(root); c.Mode != "choose" {
		t.Fatal("manual pause lost")
	}
}

func TestUnreadableChoiceNeverEnablesRemote(t *testing.T) {
	root := t.TempDir()
	node := filepath.Join(root, "private-node")
	if err := os.Mkdir(node, 0700); err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{filepath.Join(node, "tailscaled.state"), filepath.Join(root, "connection.json")} {
		if err := os.WriteFile(path, []byte("partial"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	if got := preferences(root); got.Mode != "choose" {
		t.Fatal("unexpected network selection")
	}
}

package main

import (
	"context"
	"encoding/json"
	"errors"
	"net"
	"os"
	"path/filepath"
	"strconv"
	"time"

	"mathbank.local/link/internal/lan"
	"mathbank.local/link/internal/probe"
)

func preferences(root string) probe.Choice {
	var c probe.Choice
	b, e := os.ReadFile(filepath.Join(root, "connection.json"))
	if e == nil && json.Unmarshal(b, &c) == nil && (c.Mode == "lan" || c.Mode == "tailscale" || c.Mode == "choose") {
		return c
	}
	// An unreadable choice is not consent to switch transports.
	if !os.IsNotExist(e) {
		return probe.Choice{Mode: "choose"}
	}
	// Upgrading a working private installation must not change its first launch.
	if _, err := os.Stat(filepath.Join(root, "private-node", "tailscaled.state")); err == nil {
		return probe.Choice{Mode: "tailscale"}
	}
	return probe.Choice{Mode: "choose"}
}
func saveChoice(root string, c probe.Choice) error {
	f, err := os.CreateTemp(root, ".choice-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if e := json.NewEncoder(f).Encode(c); e != nil {
		f.Close()
		return e
	}
	if e := f.Close(); e != nil {
		return e
	}
	return os.Rename(f.Name(), filepath.Join(root, "connection.json"))
}
func modes(ctx context.Context, root string, a *probe.Admin) error {
	c := preferences(root)
	manual := false
	for {
		a.Select(c.Mode, nil, "")
		session, cancel := context.WithCancel(ctx)
		done := make(chan struct{})
		go func(choice probe.Choice, fresh bool) {
			defer close(done)
			var err error
			switch choice.Mode {
			case "tailscale":
				err = startTail(session, root, a)
			case "lan":
				for session.Err() == nil {
					err = startLocal(session, root, a, choice, fresh)
					if session.Err() != nil || err == nil {
						return
					}
					a.Update("localError", "", "")
					select {
					case <-session.Done():
						return
					case <-time.After(6 * time.Second):
					}
					if saved := preferences(root); saved.Mode == "lan" && saved.IP == choice.IP && saved.Iface == choice.Iface {
						choice.Port = saved.Port
						fresh = false
					}
				}
			default:
				<-session.Done()
			}
			if err != nil && session.Err() == nil {
				if choice.Mode == "lan" {
					a.Update("localError", "", "")
				} else {
					a.Update("failed", "", "")
				}
				<-session.Done()
			}
		}(c, manual)
		select {
		case <-ctx.Done():
			cancel()
			<-done
			return nil
		case next := <-a.Switch:
			cancel()
			<-done
			last := preferences(root)
			if next.Mode == "lan" && next.IP == last.IP && next.Iface == last.Iface {
				next.Port = last.Port
			}
			if next.Mode != "lan" {
				next.IP, next.Iface, next.Port = last.IP, last.Iface, last.Port
				if e := saveChoice(root, next); e != nil {
					return e
				}
			}
			c = next
			manual = true
		}
	}
}

func startLocal(ctx context.Context, root string, a *probe.Admin, choice probe.Choice, fresh bool) error {
	var address lan.Address
	for _, v := range lan.Addresses() {
		if v.IP == choice.IP && v.Iface == choice.Iface {
			address = v
			break
		}
	}
	if address.IP == "" {
		return errors.New("interface changed")
	}
	serverID, e := lan.NewHost(root)
	if e != nil {
		return e
	}
	port, _ := strconv.Atoi(choice.Port)
	if port < 1024 || port > 65535 {
		port = 0
	}
	listener, e := address.Listen(strconv.Itoa(port))
	if e != nil && fresh && port != 0 {
		listener, e = address.Listen("0")
	}
	if e != nil {
		return e
	}
	defer listener.Close()
	hostPort := listener.Addr().String()
	_, newPort, _ := net.SplitHostPort(hostPort)
	choice.Port = newPort
	if err := saveChoice(root, choice); err != nil {
		return err
	}
	a.Select("lan", serverID, hostPort)
	if fresh {
		a.Window(true)
	}
	handler := probe.Phone{Store: a.Store, Library: a.Library, Host: serverID.Name(), LAN: serverID}
	srv := server(handler.Handler())
	defer shutdown(srv)
	defer a.Window(false)
	failed := make(chan error, 1)
	go func() { failed <- srv.Serve(serverID.Wrap(listener)) }()
	tick := time.NewTicker(5 * time.Second)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			return nil
		case err := <-failed:
			return err
		case <-tick.C:
			match := false
			for _, v := range lan.Addresses() {
				if v == address {
					match = true
					break
				}
			}
			if !match {
				return errors.New("selected address no longer active")
			}
		}
	}
}

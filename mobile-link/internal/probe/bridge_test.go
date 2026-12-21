package probe

import (
	"context"
	"encoding/json"
	"net"
	"strings"
	"testing"
	"time"

	"mathbank.local/link/internal/access"
)

func TestManagedPairingAndReplies(t *testing.T) {
	client, worker := net.Pipe()
	deadline := time.Now().Add(6 * time.Second)
	client.SetDeadline(deadline)
	worker.SetDeadline(deadline)
	defer client.Close()
	defer worker.Close()
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	parent := NewBridge(ctx, cancel, client, client)
	bridge := NewBridge(ctx, cancel, worker, worker)
	project := strings.Repeat("2", 64)
	root := t.TempDir()
	store, err := access.Open(root)
	if err != nil {
		t.Fatal(err)
	}
	store.Window(true)
	peer := access.Identity{Node: "lan:device", User: "lan", Name: "phone"}
	token := access.RandomHex(32)
	if _, err := store.Status(peer, token, "Android", true); err != nil {
		t.Fatal(err)
	}
	id := store.Snapshot().Pending[0].ID
	if e := store.Decide("allow", id); e != nil {
		t.Fatal(e)
	}
	if e := store.Grant(id, project, "paper"); e != nil {
		t.Fatal(e)
	}
	// Reopen a profile saved by the pre-integration code.
	store, err = access.Open(root)
	if err != nil {
		t.Fatal(err)
	}
	library := make(chan *Library, 1)
	go func() {
		lib := bridge.Attach()
		library <- lib
		if lib == nil {
			return
		}
		admin := &Admin{Store: store, Library: lib, Stop: cancel}
		admin.Select("choose", nil, "")
		bridge.Ready("")
		bridge.Serve(admin)
	}()
	if !parent.send(frame{Kind: "mathbank-link-1", Project: project}) {
		t.Fatal("start")
	}
	lib := <-library
	if lib == nil || !lib.Ready() {
		t.Fatal("project not attached")
	}
	if response, ok := parent.read(); !ok || response.Kind != "ready" {
		t.Fatal("no acknowledgement")
	}
	check := func(seq uint64, action, scope string) {
		t.Helper()
		if !parent.send(frame{Kind: "admin", Seq: seq, Action: action, Options: &Options{ID: id, Scope: scope}}) {
			t.Fatal("write")
		}
		s, ok := parent.read()
		if !ok || s.Kind != "state" || s.Seq != seq || s.Error != "" || s.State == nil {
			t.Fatal("admin failure")
		}
		d := s.State.Devices[0]
		if d.ID != id || d.Scope != scope || d.Project != "" {
			t.Fatal("stale grant or project leak")
		}
	}
	check(1, "status", "paper")
	status, err := store.Status(peer, token, "Android", false)
	if err != nil || lib.scope(status) != "paper" {
		t.Fatal("pairing lost")
	}
	if other := (&Library{Project: strings.Repeat("4", 64), pipe: bridge}).scope(status); other != "sample" {
		t.Fatal("cross-project escalation")
	}
	replies := make(chan bool, 2)
	for _, raw := range []string{`{"action":"config"}`, `{"kind":"admin","action":"grant","scope":"ocr"}`} {
		go func(body string) {
			reply, e := lib.exchange(ctx, status, json.RawMessage(body))
			replies <- (e == nil && string(reply) == body)
		}(raw)
	}
	first, ok := parent.read()
	second, ok2 := parent.read()
	if !ok || !ok2 || first.Seq == second.Seq {
		t.Fatal("concurrent phone requests collided")
	}
	check(2, "status", "paper")
	for _, request := range []frame{second, first} {
		if request.Kind != "library" || request.Pairing != id || request.Scope != "paper" {
			t.Fatal("wrong authority")
		}
		parent.send(frame{Kind: "reply", Seq: request.Seq, Body: request.Body})
		if !<-replies {
			t.Fatal("reply routed to wrong caller")
		}
	}
	check(3, "grant", "read")
	client.Close()
	select {
	case <-ctx.Done():
	case <-time.After(time.Second):
		t.Fatal("parent EOF did not stop worker")
	}
	if lib.Ready() {
		t.Fatal("closed worker reports ready")
	}
}

func TestManagedRejectsInvalidProject(t *testing.T) {
	for _, project := range []string{"", "/tmp", strings.Repeat("f", 65), strings.Repeat("z", 64)} {
		client, worker := net.Pipe()
		ctx, cancel := context.WithCancel(context.Background())
		bridge := NewBridge(ctx, cancel, worker, worker)
		go NewBridge(ctx, cancel, client, client).send(frame{Kind: "mathbank-link-1", Project: project})
		if bridge.Attach() != nil {
			t.Fatal("invalid binding accepted")
		}
		cancel()
		worker.Close()
		client.Close()
	}
}

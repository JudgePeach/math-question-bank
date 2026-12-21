package access

import (
	"bytes"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

var owner = Identity{Node: "node-A", User: "user1", Route: "direct", Name: "tester"}
var device = strings.Repeat("a", 64)

func openTest(t *testing.T, dir string) *Store {
	t.Helper()
	s, err := Open(dir)
	if err != nil {
		t.Fatal(err)
	}
	return s
}
func pair(t *testing.T, s *Store) Device {
	t.Helper()
	s.Window(true)
	st, err := s.Status(owner, device, "Web", true)
	if err != nil || st.State != "pending" || len(st.Code) != 6 {
		t.Fatal(err, st)
	}
	d := s.Snapshot().Pending[0]
	if d.Code != st.Code {
		t.Fatal("different challenge")
	}
	if err = s.Decide("allow", d.ID); err != nil {
		t.Fatal(err)
	}
	s.Window(false)
	return d
}
func TestApprovalWindow(t *testing.T) {
	s := openTest(t, t.TempDir())
	now := time.Unix(1000, 0)
	s.now = func() time.Time { return now }
	if _, e := s.Status(owner, device, "Web", true); e != ErrDenied {
		t.Fatal(e)
	}
	s.Window(true)
	first, _ := s.Status(owner, device, "Web", true)
	second, _ := s.Status(owner, device, "Web", true)
	if first != second || first.Remaining != 300 || len(s.Snapshot().Pending) != 1 {
		t.Fatal(first, second)
	}
	id := s.Snapshot().Pending[0].ID
	now = now.Add(5 * time.Minute)
	if s.Decide("allow", id) != ErrMissing {
		t.Fatal("accepted expired challenge")
	}
	s.Window(true)
	s.Status(owner, device, "Android", true)
	s.Window(false)
	if len(s.Snapshot().Pending) != 0 {
		t.Fatal("window did not close")
	}
	s.Window(true)
	for i := range 10 {
		if _, e := s.Status(owner, fmt.Sprintf("%064x", i), "Web", true); e != nil {
			t.Fatal(e)
		}
	}
	if _, e := s.Status(owner, device, "Web", true); e != ErrTooMany {
		t.Fatal(e)
	}
	if e := s.Decide("deny", s.Snapshot().Pending[0].ID); e != nil {
		t.Fatal(e)
	}
	if len(s.Snapshot().Devices) != 0 {
		t.Fatal("unapproved device")
	}
}
func TestIdentityAndPersistence(t *testing.T) {
	dir := t.TempDir()
	s := openTest(t, dir)
	d := pair(t, s)
	if _, err := s.Receipt(owner, device, d.ID, "receipt", &Receipt{SHA: "digest", Size: 12}); err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(dir, "paired-devices.json")
	data, _ := os.ReadFile(file)
	mode, _ := os.Stat(file)
	if bytes.Contains(data, []byte(device)) || bytes.Contains(data, []byte(`"code"`)) || mode.Mode().Perm() != 0600 {
		t.Fatal("stored private data")
	}
	s = openTest(t, dir)
	for _, v := range []struct {
		p Identity
		k string
	}{{Identity{Node: owner.Node, User: "other"}, device}, {Identity{Node: "other", User: owner.User}, device}, {owner, ""}, {owner, device + "a"}} {
		if st, _ := s.Status(v.p, v.k, "Web", false); st.State == "ready" {
			t.Fatal("identity changed")
		}
		if _, e := s.Receipt(v.p, v.k, d.ID, "receipt", nil); e != ErrLocked {
			t.Fatal(e)
		}
	}
	if st, e := s.Status(owner, device, "Web", false); e != nil || st.State != "ready" {
		t.Fatal("lost approval", e)
	}
	if r, e := s.Receipt(owner, device, d.ID, "receipt", nil); e != nil || r.SHA != "digest" {
		t.Fatal("lost receipt", e)
	}
	if e := s.Decide("revoke", d.ID); e != nil {
		t.Fatal(e)
	}
	if len(openTest(t, dir).Snapshot().Devices) != 0 {
		t.Fatal("revoke lost after reopen")
	}
	if _, e := s.Receipt(owner, device, d.ID, "receipt", &Receipt{}); e != ErrLocked {
		t.Fatal(e)
	}
	renewed := pair(t, s)
	if got, _ := s.Status(owner, device, "Web", false); got.Pairing == d.ID || got.Pairing != renewed.ID {
		t.Fatal("re-pair must get its own receipt scope")
	}
	if _, e := s.Receipt(owner, device, renewed.ID, "receipt", nil); e != ErrMissing {
		t.Fatal("previous approval leaked")
	}
}
func TestReceiptRetries(t *testing.T) {
	s := openTest(t, t.TempDir())
	d := pair(t, s)
	var wg sync.WaitGroup
	for range 12 {
		wg.Go(func() {
			r, e := s.Receipt(owner, device, d.ID, "1", &Receipt{SHA: "a"})
			if e != nil || r.ID != "1" {
				t.Error(e)
			}
		})
	}
	wg.Wait()
	if len(s.approved[owner.key(device)].History) != 1 {
		t.Fatal("duplicate receipt")
	}
	if _, e := s.Receipt(owner, device, d.ID, "1", &Receipt{SHA: "b"}); e != ErrConflict {
		t.Fatal("conflicting id accepted")
	}
	for i := range MaxReceipts {
		if _, e := s.Receipt(owner, device, d.ID, fmt.Sprint(2+i), &Receipt{SHA: "c"}); e != nil {
			t.Fatal(e)
		}
	}
	if _, e := s.Receipt(owner, device, d.ID, "1", nil); e != ErrMissing {
		t.Fatal("old receipt retained")
	}
}
func TestFailedPersistence(t *testing.T) {
	s := openTest(t, t.TempDir())
	s.Window(true)
	s.Status(owner, device, "Web", true)
	id := s.Snapshot().Pending[0].ID
	s.path = filepath.Join(t.TempDir(), "missing", "db.json")
	if e := s.Decide("allow", id); e != ErrSave || len(s.Snapshot().Devices) > 0 {
		t.Fatal("approval without persistence")
	}
	s.path = filepath.Join(t.TempDir(), "db.json")
	if e := s.Decide("allow", id); e != nil {
		t.Fatal(e)
	}
	s.path = filepath.Join(t.TempDir(), "missing", "db.json")
	if _, e := s.Receipt(owner, device, id, "r", &Receipt{}); e != ErrSave {
		t.Fatal(e)
	}
	if _, e := s.Receipt(owner, device, id, "r", nil); e != ErrMissing {
		t.Fatal("receipt without persistence")
	}
}

func TestAccessGrantAndDrop(t *testing.T) {
	root := t.TempDir()
	store := openTest(t, root)
	d := pair(t, store)
	st, _ := store.Status(owner, device, "Android", false)
	if st.Scope != "" || st.Project != "" {
		t.Fatal("implicit library access")
	}
	if e := store.Grant(d.ID, "bank", "admin"); e != ErrDenied {
		t.Fatal("unexpected role")
	}
	if e := store.Grant(d.ID, "bank", "read"); e != nil {
		t.Fatal(e)
	}
	reopened := openTest(t, root)
	st, _ = reopened.Status(owner, device, "Android", false)
	if st.Scope != "read" || st.Project != "bank" {
		t.Fatal("lost per-project grant")
	}
	if e := reopened.Grant(d.ID, "bank", "sample"); e != nil {
		t.Fatal(e)
	}
	st, _ = reopened.Status(owner, device, "Android", false)
	if st.State != "ready" || st.Scope != "sample" {
		t.Fatal("scope downgrade broke pairing")
	}
}

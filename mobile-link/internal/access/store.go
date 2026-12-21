// Package access keeps the private node and the individual app/browser paired together.
// Decisions are made locally, never from the phone or a forwarded identity header.
package access

import (
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"math/big"
	"os"
	"path/filepath"
	"slices"
	"sort"
	"sync"
	"time"
)

const MaxReceipts = 32

var (
	ErrLocked   = errors.New("unpaired")
	ErrDenied   = errors.New("closed")
	ErrTooMany  = errors.New("busy")
	ErrMissing  = errors.New("missing")
	ErrConflict = errors.New("conflict")
	ErrSave     = errors.New("storage")
)

type Identity struct {
	Node    string `json:"node"`
	User    string `json:"user"`
	Name    string `json:"name"`
	OS      string `json:"os"`
	Account string `json:"account"`
	Route   string `json:"route"`
}

func (p Identity) Valid() bool { return p.Node != "" && p.User != "" }
func (p Identity) key(token string) string {
	return fmt.Sprintf("%x", sha256.Sum256([]byte(p.Node+"\x00"+p.User+"\x00"+token)))
}

type Device struct {
	Identity
	Scope    string   `json:"scope,omitempty"`
	Project  string   `json:"project,omitempty"`
	ID       string   `json:"id"`
	Client   string   `json:"client"`
	Code     string   `json:"code,omitempty"`
	Expires  int64    `json:"expires,omitempty"`
	LastSeen int64    `json:"lastSeen"`
	Last     *Receipt `json:"last,omitempty"`
}
type Receipt struct {
	ID     string `json:"id"`
	SHA    string `json:"sha256"`
	Size   int    `json:"bytes"`
	Width  int    `json:"width"`
	Height int    `json:"height"`
	At     int64  `json:"at"`
}
type entry struct {
	Device
	History []Receipt `json:"history,omitempty"`
}
type Snapshot struct {
	Until   int64    `json:"until"`
	Pending []Device `json:"pending"`
	Devices []Device `json:"devices"`
}
type Status struct {
	Scope     string `json:"scope,omitempty"`
	Project   string `json:"-"`
	State     string `json:"state"`
	Code      string `json:"code,omitempty"`
	Remaining int64  `json:"remaining,omitempty"`
	Route     string `json:"route,omitempty"`
	Pairing   string `json:"pairing,omitempty"`
}
type Store struct {
	mu       sync.Mutex
	path     string
	now      func() time.Time
	until    int64
	pending  map[string]Device
	approved map[string]entry
}

func RandomHex(size int) string {
	b := make([]byte, size)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}
func Open(dir string) (*Store, error) {
	if err := os.MkdirAll(dir, 0700); err != nil {
		return nil, err
	}
	s := &Store{path: filepath.Join(dir, "paired-devices.json"), now: time.Now, pending: map[string]Device{}, approved: map[string]entry{}}
	raw, err := os.ReadFile(s.path)
	if os.IsNotExist(err) {
		return s, nil
	}
	if err != nil {
		return nil, err
	}
	if err = json.Unmarshal(raw, &s.approved); err != nil || s.approved == nil {
		return nil, ErrSave
	}
	for k, v := range s.approved {
		if len(k) != 64 || !v.Valid() || v.ID == "" || v.Code != "" {
			return nil, ErrSave
		}
		v.Route = "unknown"
		s.approved[k] = v
	}
	return s, nil
}
func (s *Store) saveLocked() error {
	raw, err := json.Marshal(s.approved)
	if err != nil {
		return ErrSave
	}
	f, err := os.CreateTemp(filepath.Dir(s.path), ".devices-*")
	if err != nil {
		return ErrSave
	}
	defer os.Remove(f.Name())
	if _, err = f.Write(raw); err == nil {
		err = f.Sync()
	}
	if e := f.Close(); e != nil || err != nil {
		return ErrSave
	}
	if os.Rename(f.Name(), s.path) != nil {
		return ErrSave
	}
	return nil
}
func (s *Store) expireLocked() int64 {
	now := s.now().Unix()
	if now >= s.until {
		s.until = 0
	}
	for k, d := range s.pending {
		if d.Expires <= now {
			delete(s.pending, k)
		}
	}
	return now
}
func (s *Store) Window(open bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if open {
		s.until = s.now().Add(5 * time.Minute).Unix()
	} else {
		s.until = 0
		clear(s.pending)
	}
}
func (s *Store) Status(p Identity, token, client string, request bool) (Status, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if !p.Valid() {
		return Status{}, ErrLocked
	}
	now := s.expireLocked()
	k := p.key(token)
	if record, ok := s.approved[k]; ok && token != "" {
		record.LastSeen = now
		record.Identity = p
		s.approved[k] = record
		// This non-secret ID scopes the local receipt to this particular approval.
		// A fresh approval after revocation must not inherit the previous history.
		return Status{State: "ready", Route: p.Route, Pairing: record.ID, Scope: record.Scope, Project: record.Project}, nil
	}
	if d, ok := s.pending[k]; ok {
		return Status{State: "pending", Code: d.Code, Remaining: d.Expires - now}, nil
	}
	if !request {
		if s.until == 0 {
			return Status{State: "closed"}, nil
		}
		return Status{State: "idle"}, nil
	}
	if token == "" || s.until == 0 {
		return Status{}, ErrDenied
	}
	if len(s.pending) >= 10 || len(s.approved) >= 32 {
		return Status{}, ErrTooMany
	}
	// One short-lived on-screen comparison value per pending request.
	var code string
	for code == "" {
		n, err := rand.Int(rand.Reader, big.NewInt(1000000))
		if err != nil {
			return Status{}, ErrSave
		}
		code = fmt.Sprintf("%06d", n)
		for _, d := range s.pending {
			if d.Code == code {
				code = ""
				break
			}
		}
	}
	d := Device{Identity: p, ID: RandomHex(16), Client: client, Code: code, Expires: s.until, LastSeen: now}
	s.pending[k] = d
	return Status{State: "pending", Code: code, Remaining: d.Expires - now}, nil
}
func ScopeValid(level string) bool {
	return slices.Contains([]string{"sample", "read", "paper", "edit", "ocr"}, level)
}

// A prior sample pairing never implicitly grants access to a real library.
func (s *Store) Grant(id, project, scope string) error {
	if !ScopeValid(scope) || project == "" {
		return ErrDenied
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	for k, rec := range s.approved {
		if rec.ID != id {
			continue
		}
		before := rec
		rec.Project = project
		rec.Scope = scope
		s.approved[k] = rec
		if err := s.saveLocked(); err != nil {
			s.approved[k] = before
			return err
		}
		return nil
	}
	return ErrMissing
}

func (s *Store) Decide(action, id string) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.expireLocked()
	if action == "revoke" {
		for k, r := range s.approved {
			if r.ID != id {
				continue
			}
			delete(s.approved, k)
			if err := s.saveLocked(); err != nil {
				s.approved[k] = r
				return err
			}
			return nil
		}
	} else if action == "allow" || action == "deny" {
		for k, d := range s.pending {
			if d.ID != id {
				continue
			}
			if action == "allow" {
				if len(s.approved) >= 32 {
					return ErrTooMany
				}
				d.Code = ""
				d.Expires = 0
				s.approved[k] = entry{Device: d}
				if err := s.saveLocked(); err != nil {
					delete(s.approved, k)
					return err
				}
			}
			delete(s.pending, k)
			return nil
		}
	}
	return ErrMissing
}
func (s *Store) Snapshot() Snapshot {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.expireLocked()
	out := Snapshot{Until: s.until, Pending: []Device{}, Devices: []Device{}}
	for _, d := range s.pending {
		out.Pending = append(out.Pending, d)
	}
	for _, r := range s.approved {
		out.Devices = append(out.Devices, r.Device)
	}
	for _, list := range [][]Device{out.Devices, out.Pending} {
		sort.Slice(list, func(i, j int) bool { return list[i].ID < list[j].ID })
	}
	return out
}

// Receipt looks up an existing receipt, or atomically creates it after upload.
// Authorization is checked again after reading the body, including on repeated requests.
func (s *Store) Receipt(p Identity, token, pairing, id string, newValue *Receipt) (Receipt, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	k := p.key(token)
	record, ok := s.approved[k]
	if !ok || token == "" || record.ID != pairing {
		return Receipt{}, ErrLocked
	}
	for _, r := range record.History {
		if r.ID == id {
			if newValue != nil && newValue.SHA != r.SHA {
				return Receipt{}, ErrConflict
			}
			return r, nil
		}
	}
	if newValue == nil {
		return Receipt{}, ErrMissing
	}
	r := *newValue
	r.At = s.now().Unix()
	r.ID = id
	old := record
	record.Last = &r
	record.History = append(slices.Clone(record.History), r)
	if len(record.History) > MaxReceipts {
		record.History = record.History[1:]
	}
	s.approved[k] = record
	if err := s.saveLocked(); err != nil {
		s.approved[k] = old
		return Receipt{}, err
	}
	return r, nil
}

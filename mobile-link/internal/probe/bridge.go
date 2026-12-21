package probe

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"io"
	"sync"
	"time"
)

// Private inherited pipes carry both directions, including on Windows with no
// Unix sockets. Commands are top-level parent frames. A phone can supply only
// the nested body of an outgoing library frame, never a command or grant.
const frameLimit = (4 << 20) + 16384

type frame struct {
	Kind    string          `json:"kind"`
	Seq     uint64          `json:"seq,omitempty"`
	Project string          `json:"project,omitempty"`
	Action  string          `json:"action,omitempty"`
	Options *Options        `json:"options,omitempty"`
	State   *State          `json:"state,omitempty"`
	Error   string          `json:"error,omitempty"`
	Pairing string          `json:"pairing,omitempty"`
	Scope   string          `json:"scope,omitempty"`
	Body    json.RawMessage `json:"body,omitempty"`
}

type Bridge struct {
	ctx     context.Context
	stop    context.CancelFunc
	in      io.Reader
	out     io.Writer
	write   sync.Mutex
	pending sync.Mutex
	next    uint64
	wait    map[uint64]chan json.RawMessage
}

func NewBridge(ctx context.Context, stop context.CancelFunc, in io.Reader, out io.Writer) *Bridge {
	return &Bridge{ctx: ctx, stop: stop, in: in, out: out, wait: make(map[uint64]chan json.RawMessage)}
}
func (b *Bridge) send(m frame) bool {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if enc.Encode(m) != nil || buf.Len() > frameLimit {
		return false
	}
	b.write.Lock()
	defer b.write.Unlock()
	if binary.Write(b.out, binary.BigEndian, uint32(buf.Len())) != nil {
		b.stop()
		return false
	}
	if _, err := buf.WriteTo(b.out); err != nil {
		b.stop()
		return false
	}
	return true
}
func (b *Bridge) read() (frame, bool) {
	var m frame
	var n uint32
	if binary.Read(b.in, binary.BigEndian, &n) != nil || n < 2 || n > frameLimit {
		return m, false
	}
	data := make([]byte, n)
	if _, err := io.ReadFull(b.in, data); err != nil {
		return m, false
	}
	if json.Unmarshal(data, &m) != nil {
		return frame{}, false
	}
	return m, true
}

// Only the desktop supplies this hash. No command-line path, environment
// variable, or phone address can choose the project.
func (b *Bridge) Attach() *Library {
	m, ok := b.read()
	if !ok || m.Kind != "mathbank-link-1" || !tokenPattern.MatchString(m.Project) {
		return nil
	}
	return &Library{Project: m.Project, pipe: b}
}
func (b *Bridge) Ready(reason string) bool {
	return b.send(frame{Kind: "ready", Error: reason})
}

func (b *Bridge) Serve(a *Admin) {
	defer b.stop()
	for {
		m, ok := b.read()
		if !ok || m.Seq == 0 {
			return
		}
		switch m.Kind {
		case "reply":
			b.pending.Lock()
			response := b.wait[m.Seq]
			delete(b.wait, m.Seq)
			b.pending.Unlock()
			if response != nil {
				response <- m.Body
			}
		case "admin":
			var reason string
			if m.Action != "status" {
				if m.Options == nil {
					return
				}
				_, reason = a.Apply(m.Action, *m.Options)
			}
			s := a.State()
			if !b.send(frame{Kind: "state", Seq: m.Seq, State: &s, Error: reason}) {
				return
			}
		default:
			return
		}
	}
}

func (b *Bridge) exchange(ctx context.Context, pairing, scope string, body json.RawMessage) (json.RawMessage, error) {
	if !idPattern.MatchString(pairing) || scope == "sample" || len(body) > 4<<20 {
		return nil, errDesktop
	}
	response := make(chan json.RawMessage, 1)
	b.pending.Lock()
	b.next++
	seq := b.next
	b.wait[seq] = response
	b.pending.Unlock()
	defer func() { b.pending.Lock(); delete(b.wait, seq); b.pending.Unlock() }()
	if !b.send(frame{Kind: "library", Seq: seq, Pairing: pairing, Scope: scope, Body: body}) {
		return nil, errDesktop
	}
	select {
	case data := <-response:
		if len(data) >= 2 && len(data) <= 4<<20 {
			return data, nil
		}
	case <-ctx.Done():
	case <-b.ctx.Done():
	case <-time.After(30 * time.Second):
	}
	return nil, errDesktop
}

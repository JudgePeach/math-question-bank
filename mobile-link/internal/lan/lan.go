// Package lan implements account-free pairing over TLS 1.3.
// No discovery broadcasts, remote sign-in, port mappings or system CA changes.
package lan

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"crypto/subtle"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math/big"
	"net"
	"net/netip"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"
)

const serverName = "desktop.mathbank.invalid"
const life = 5 * time.Minute

var ErrPair = errors.New("invalid local invitation")

// Credentials are self-contained, private to each installation. Only the public
// DER of the desktop certificate goes into a short-lived enrollment QR.
type credentials struct{ Public, Private []byte }

func atomic(path string, b []byte) error {
	f, e := os.CreateTemp(filepath.Dir(path), ".link-")
	if e != nil {
		return e
	}
	defer os.Remove(f.Name())
	if _, e = f.Write(b); e == nil {
		e = f.Sync()
	}
	if err := f.Close(); err != nil {
		return err
	}
	if e != nil {
		return e
	}
	return os.Rename(f.Name(), path)
}

func certificate(root string, server bool) (tls.Certificate, error) {
	name := "phone"
	usage := x509.ExtKeyUsageClientAuth
	if server {
		name = "mac"
		usage = x509.ExtKeyUsageServerAuth
	}
	path := filepath.Join(root, "lan-"+name+".json")
	data, e := os.ReadFile(path)
	var value credentials
	if os.IsNotExist(e) {
		pub, priv, e := ed25519.GenerateKey(rand.Reader)
		if e != nil {
			return tls.Certificate{}, e
		}
		serial, e := rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 120))
		if e != nil {
			return tls.Certificate{}, e
		}
		now := time.Now()
		template := &x509.Certificate{
			SerialNumber: serial, Subject: pkix.Name{CommonName: "MB-" + name},
			NotBefore: now.Add(-24 * time.Hour), NotAfter: now.AddDate(10, 0, 0),
			KeyUsage: x509.KeyUsageDigitalSignature, ExtKeyUsage: []x509.ExtKeyUsage{usage},
			BasicConstraintsValid: true,
		}
		if server {
			template.DNSNames = []string{serverName}
		}
		value.Public, e = x509.CreateCertificate(rand.Reader, template, template, pub, priv)
		if e != nil {
			return tls.Certificate{}, e
		}
		value.Private = priv
		data, e = json.Marshal(value)
		if e != nil {
			return tls.Certificate{}, e
		}
		if e = atomic(path, data); e != nil {
			return tls.Certificate{}, e
		}
	} else if e != nil {
		return tls.Certificate{}, e
	}
	if json.Unmarshal(data, &value) != nil || len(value.Private) != ed25519.PrivateKeySize {
		return tls.Certificate{}, ErrPair
	}
	leaf, e := x509.ParseCertificate(value.Public)
	if e != nil {
		return tls.Certificate{}, e
	}
	key := ed25519.PrivateKey(value.Private)
	pk, ok := leaf.PublicKey.(ed25519.PublicKey)
	if !ok || !pk.Equal(key.Public()) {
		return tls.Certificate{}, ErrPair
	}
	return tls.Certificate{Certificate: [][]byte{value.Public}, PrivateKey: key, Leaf: leaf}, nil
}
func identity(leaf *x509.Certificate) string {
	digest := sha256.Sum256(leaf.RawSubjectPublicKeyInfo)
	return hex.EncodeToString(digest[:])
}
func PeerID(conn *tls.ConnectionState) string {
	if conn == nil || len(conn.PeerCertificates) != 1 {
		return ""
	}
	leaf := conn.PeerCertificates[0]
	if time.Now().Before(leaf.NotBefore) || time.Now().After(leaf.NotAfter) || leaf.PublicKeyAlgorithm != x509.Ed25519 {
		return ""
	}
	// TLS CertificateVerify has already proved possession. Authorization separately
	// requires the invite on first enrollment and the paired installation thereafter.
	return identity(leaf)
}

type Host struct {
	cert    tls.Certificate
	mu      sync.Mutex
	secret  string
	expires time.Time
}

func NewHost(root string) (*Host, error) {
	cert, err := certificate(root, true)
	if err != nil {
		return nil, err
	}
	return &Host{cert: cert}, nil
}
func (h *Host) Wrap(l net.Listener) net.Listener {
	return tls.NewListener(l, &tls.Config{
		Certificates: []tls.Certificate{h.cert}, MinVersion: tls.VersionTLS13,
		ClientAuth: tls.RequireAnyClientCert, SessionTicketsDisabled: true,
		NextProtos: []string{"h2", "http/1.1"},
	})
}
func (h *Host) Name() string { return "mb-" + identity(h.cert.Leaf)[:16] + ".lan" }
func (h *Host) Open(address string) string {
	h.mu.Lock()
	defer h.mu.Unlock()
	var invite [24]byte
	rand.Read(invite[:])
	h.secret = hex.EncodeToString(invite[:])
	h.expires = time.Now().Add(life)
	return "MBL1|" + address + "|" + h.secret + "|" + base64.RawURLEncoding.EncodeToString(h.cert.Certificate[0])
}
func (h *Host) Close() { h.mu.Lock(); defer h.mu.Unlock(); h.secret = "" }
func (h *Host) Invited(secret string, consume bool) bool {
	h.mu.Lock()
	defer h.mu.Unlock()
	if h.secret == "" || time.Now().After(h.expires) || subtle.ConstantTimeCompare([]byte(h.secret), []byte(secret)) != 1 {
		return false
	}
	if consume {
		h.secret = ""
	}
	return true
}
func (h *Host) Opened() bool {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.secret != "" && time.Now().Before(h.expires)
}

type Target struct {
	Address netip.AddrPort
	Public  []byte
	Invite  string `json:"-"`
}

var invitePattern = regexp.MustCompile(`^[0-9a-f]{48}$`)

func Parse(raw string) (Target, error) {
	parts := strings.Split(raw, "|")
	if len(raw) > 1700 || len(parts) != 4 || parts[0] != "MBL1" || !invitePattern.MatchString(parts[2]) {
		return Target{}, ErrPair
	}
	a, e := netip.ParseAddrPort(parts[1])
	if e != nil || !a.Addr().Is4() || !a.Addr().IsGlobalUnicast() || a.Addr().IsLoopback() || a.Port() < 1024 {
		return Target{}, ErrPair
	}
	b, e := base64.RawURLEncoding.DecodeString(parts[3])
	if e != nil {
		return Target{}, ErrPair
	}
	t := Target{a, b, parts[2]}
	if _, e = t.Leaf(); e != nil {
		return Target{}, ErrPair
	}
	return t, nil
}
func (t Target) Leaf() (*x509.Certificate, error) {
	c, err := x509.ParseCertificate(t.Public)
	if err != nil || c.IsCA || c.PublicKeyAlgorithm != x509.Ed25519 || c.VerifyHostname(serverName) != nil || len(c.DNSNames) != 1 {
		return nil, ErrPair
	}
	if c.CheckSignature(c.SignatureAlgorithm, c.RawTBSCertificate, c.Signature) != nil {
		return nil, ErrPair
	}
	return c, nil
}
func (t Target) Name() string {
	leaf, e := t.Leaf()
	if e != nil {
		return ""
	}
	return "mb-" + identity(leaf)[:16] + ".lan"
}
func (t Target) Save(root string) error {
	raw, e := json.Marshal(t)
	if e != nil {
		return e
	}
	return atomic(filepath.Join(root, "lan-last.json"), raw)
}
func Load(root string) (Target, error) {
	b, e := os.ReadFile(filepath.Join(root, "lan-last.json"))
	if e != nil {
		return Target{}, e
	}
	var t Target
	if json.Unmarshal(b, &t) != nil || !t.Address.Addr().Is4() || !t.Address.Addr().IsGlobalUnicast() || t.Address.Port() < 1024 || t.Name() == "" {
		return Target{}, ErrPair
	}
	return t, nil
}

func (t Target) TLS(root string) (*tls.Config, error) {
	leaf, e := t.Leaf()
	if e != nil {
		return nil, e
	}
	cert, e := certificate(root, false)
	if e != nil {
		return nil, e
	}
	pool := x509.NewCertPool()
	pool.AddCert(leaf)
	// This private trust pool accepts only the scanned leaf. The OS trust store
	// stays untouched and crypto/tls still checks name, validity and key usage.
	return &tls.Config{MinVersion: tls.VersionTLS13, ServerName: serverName, RootCAs: pool,
		Certificates: []tls.Certificate{cert}}, nil
}

type Address struct {
	Iface  string       `json:"iface"`
	Label  string       `json:"label"`
	IP     string       `json:"ip"`
	Prefix netip.Prefix `json:"-"`
}

type subnetListener struct {
	net.Listener
	prefix netip.Prefix
}

func (s subnetListener) Accept() (net.Conn, error) {
	for {
		c, e := s.Listener.Accept()
		if e != nil {
			return nil, e
		}
		addr, err := netip.ParseAddrPort(c.RemoteAddr().String())
		if err == nil && s.prefix.Contains(addr.Addr().Unmap()) {
			return c, nil
		}
		c.Close()
	}
}
func (a Address) Listen(port string) (net.Listener, error) {
	if a.IP == "" || !a.Prefix.IsValid() {
		return nil, ErrPair
	}
	ln, e := net.Listen("tcp4", net.JoinHostPort(a.IP, port))
	if e != nil {
		return nil, e
	}
	return subnetListener{ln, a.Prefix}, nil
}

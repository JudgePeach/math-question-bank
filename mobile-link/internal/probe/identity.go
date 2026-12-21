package probe

import (
	"context"
	"errors"
	"mathbank.local/link/internal/access"
	"mathbank.local/link/internal/tail"
	"strings"
	"tailscale.com/client/local"
)

func IdentifyPeer(c *local.Client) Identify {
	return func(ctx context.Context, addr string) (access.Identity, error) {
		who, e := c.WhoIs(ctx, addr)
		if e != nil || who.Node == nil || who.UserProfile == nil || who.Node.Expired || who.Node.StableID == "" || who.Node.User == 0 {
			return access.Identity{}, errors.New("no verified peer")
		}
		// Only trust Tailscale's view of the TCP peer.
		n := who.Node
		info := access.Identity{Node: string(n.StableID), User: n.User.String(), Name: strings.SplitN(n.Name, ".", 2)[0], Account: who.UserProfile.LoginName, Route: "unknown"}
		if n.Hostinfo.Valid() {
			info.OS = n.Hostinfo.OS()
		}
		if st, e := c.Status(ctx); e == nil {
			info.Route = tail.Route(st.Peer[n.Key])
		}
		return info, nil
	}
}

//go:build !windows && !mb_component

// Original Mac shell, retained for existing development installations.
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"mathbank.local/link/internal/access"
	"mathbank.local/link/internal/probe"
	"net"
	"net/http"
	"os"
	"os/exec"
	"os/signal"
	"syscall"
)

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, "启动失败。"+err.Error())
		os.Exit(1)
	}
}
func run() error {
	root, lock, e := profile()
	if e != nil {
		return e
	}
	defer lock.Close()
	store, err := access.Open(root)
	if err != nil {
		return errors.New("无法读取配对记录，保留原文件。")
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM, syscall.SIGHUP)
	defer stop()
	ln, err := net.Listen("tcp4", "127.0.0.1:0")
	if err != nil {
		return errors.New("本机管理页端口不可用。")
	}
	library := probe.InstalledLibrary()
	a := &probe.Admin{Switch: make(chan probe.Choice, 1), Store: store, Address: ln.Addr().String(), Secret: access.RandomHex(32), Stop: stop, Library: library}
	a.Update("starting", "", "")
	admin := server(a.Handler())
	go func() {
		if err := admin.Serve(ln); err != nil && err != http.ErrServerClosed {
			stop()
		}
	}()
	defer shutdown(admin)
	url := "http://" + a.Address + "/#" + a.Secret
	if len(os.Args) == 2 && os.Args[1] == "--app" {
		// Private pipe owned by the enclosing app. A crash must not leave an orphan listener.
		fmt.Println(url)
		go func() { _, _ = io.Copy(io.Discard, os.Stdin); stop() }()
	} else {
		fmt.Println("MathBank Link  ·  手机连接\n请保留此窗口。通过管理页或 Ctrl+C 停止。")
		if err := exec.Command("/usr/bin/open", url).Run(); err != nil {
			fmt.Println("本机管理页（不要分享）", url)
		}
	}
	// Never reuse another service's ambient credentials.
	for _, name := range []string{"TS_AUTHKEY", "TS_AUTH_KEY", "TS_CONTROL_URL", "TS_CLIENT_ID", "TS_CLIENT_SECRET", "TS_ID_TOKEN", "TSNET_FORCE_LOGIN", "TS_AUDIENCE"} {
		_ = os.Unsetenv(name)
	}
	return modes(ctx, root, a)
}

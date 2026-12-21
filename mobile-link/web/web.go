// Package web embeds only the source assets used by each surface.
package web

import (
	"embed"
	"mime"
	"net/http"
	"path"
	"regexp"
)

//go:embed phone/* desk/*
var data embed.FS

func asset(file string) http.HandlerFunc {
	b, err := data.ReadFile(file)
	if err != nil {
		panic(err)
	}
	typ := mime.TypeByExtension(path.Ext(file))
	return func(w http.ResponseWriter, _ *http.Request) { w.Header().Set("Content-Type", typ); _, _ = w.Write(b) }
}
func Phone(name string) http.HandlerFunc { return asset("phone/" + name) }
func Desk(name string) http.HandlerFunc  { return asset("desk/" + name) }

var mathFile = regexp.MustCompile(`^(katex\.min\.(js|css)|fonts/KaTeX_[A-Za-z0-9_-]+\.woff2|stix/math\.css|stix/(regular|italic|bold|bold-italic)\.woff2)$`)

func Math(w http.ResponseWriter, r *http.Request) {
	name := r.PathValue("asset")
	if !mathFile.MatchString(name) {
		http.NotFound(w, r)
		return
	}
	b, err := data.ReadFile("phone/math/" + name)
	if err != nil {
		http.NotFound(w, r)
		return
	}
	w.Header().Set("Content-Type", mime.TypeByExtension(path.Ext(name)))
	w.Header().Set("Cache-Control", "private, max-age=86400")
	_, _ = w.Write(b)
}

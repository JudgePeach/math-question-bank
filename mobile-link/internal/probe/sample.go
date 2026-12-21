package probe

import (
	"bytes"
	"crypto/sha256"
	"fmt"
	"golang.org/x/image/font"
	"golang.org/x/image/font/gofont/goregular"
	"golang.org/x/image/font/opentype"
	"golang.org/x/image/math/fixed"
	"image"
	"image/color"
	"image/draw"
	"image/png"
	"math"
)

// A real diagram is sent down the tunnel, not shipped in the Android package.
func Sample() map[string]any {
	const W, H = 1080, 526
	c := image.NewRGBA(image.Rect(0, 0, W, H))
	azure := color.RGBA{27, 83, 170, 255}
	ink := color.RGBA{18, 48, 85, 255}
	aqua := color.RGBA{0, 126, 110, 255}
	bg := color.RGBA{246, 249, 253, 255}
	faint := color.RGBA{216, 227, 240, 255}
	draw.Draw(c, c.Bounds(), image.NewUniform(bg), image.Point{}, draw.Src)
	circle := func(x, y, r int, col color.RGBA) {
		for a := -r; a <= r; a++ {
			for b := -r; b <= r; b++ {
				if a*a+b*b <= r*r {
					c.SetRGBA(x+a, y+b, col)
				}
			}
		}
	}
	line := func(x1, y1, x2, y2, r int, col color.RGBA) {
		n := max(abs(x2-x1), abs(y2-y1), 1)
		for i := 0; i <= n; i++ {
			circle(x1+(x2-x1)*i/n, y1+(y2-y1)*i/n, r, col)
		}
	}
	for i := 24; i < W; i += 36 {
		for j := 20; j < H; j += 36 {
			circle(i, j, 2, faint)
		}
	}
	// A(300,443), B(780,83), C(780,443), with AC:BC = 4:3.
	for x := 300; x <= 780; x++ {
		for y := 443 - (x-300)*3/4; y < 443; y++ {
			c.SetRGBA(x, y, color.RGBA{222, 237, 254, 255})
		}
	}
	line(300, 443, 780, 443, 3, ink)
	line(780, 443, 780, 83, 3, ink)
	line(300, 443, 780, 83, 4, azure)
	line(744, 443, 744, 407, 2, ink)
	line(744, 407, 780, 407, 2, ink)
	for t := 0.; t < math.Atan(.75); t += .002 {
		circle(300+int(95*math.Cos(t)), 443-int(95*math.Sin(t)), 3, aqua)
	}
	for _, p := range [][2]int{{300, 443}, {780, 443}, {780, 83}} {
		circle(p[0], p[1], 8, ink)
	}
	f, _ := opentype.Parse(goregular.TTF)
	face, _ := opentype.NewFace(f, &opentype.FaceOptions{Size: 44, DPI: 72, Hinting: font.HintingFull})
	defer face.Close()
	label := func(x, y int, text string, col color.RGBA) {
		d := font.Drawer{Dst: c, Src: image.NewUniform(col), Face: face, Dot: fixed.P(x, y)}
		d.DrawString(text)
	}
	label(244, 469, "A", ink)
	label(800, 81, "B", ink)
	label(805, 470, "C", ink)
	label(526, 496, "4", ink)
	label(808, 280, "3", ink)
	var out bytes.Buffer
	if err := png.Encode(&out, c); err != nil {
		panic(err)
	}
	return map[string]any{"id": "demo-01", "content": "在直角三角形 ABC 中，∠C = 90°，AC = 4，BC = 3。求 sin A 的值。", "solution": "由勾股定理得 AB = 5，所以 sin A = BC / AB = 3/5。", "picture": out.Bytes(), "sha256": fmt.Sprintf("%x", sha256.Sum256(out.Bytes()))}
}
func abs(n int) int {
	if n < 0 {
		return -n
	}
	return n
}

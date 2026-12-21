#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export MC="${MC:-$HOME/.cache/mathbank-link}"
export PATH="$MC/go/bin:$PATH"
export GOPATH="${GOPATH:-$MC/gopath}" GOCACHE="${GOCACHE:-$MC/go-cache}"
export GOMAXPROCS=8
variant=mac
flag=""
if [ "${1:-}" = smoke ];then variant=mac-smoke;flag="-D LINK_SMOKE";fi
app="$PWD/build/$variant/MathBank Link.app"
bin="$app/Contents/MacOS"
mkdir -p "$bin" "$app/Contents/Resources" build/AppIcon.iconset
bash scripts/math.sh
go build -trimpath -buildvcs=false -tags ts_omit_logtail,ts_omit_portmapper,ts_omit_webclient -ldflags='-s -w -buildid=' -o "$bin/MathBankPrivateNode" ./cmd/desk
swiftc -O -swift-version 5 -target arm64-apple-macosx13.0 $flag -o "$bin/MathBankLink" macos/main.swift
cp macos/Info.plist "$app/Contents/"
for size in 16 32 128 256 512; do
  sips -z "$size" "$size" web/phone/logo.png --out "build/AppIcon.iconset/icon_${size}x${size}.png" >/dev/null
  n=$(( size * 2 ))
  sips -z "$n" "$n" web/phone/logo.png --out "build/AppIcon.iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns build/AppIcon.iconset -o "$app/Contents/Resources/AppIcon.icns"
codesign --force --sign - "$bin/MathBankPrivateNode"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
du -sh "$app"

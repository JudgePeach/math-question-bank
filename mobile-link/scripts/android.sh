#!/bin/bash
# Standalone Kotlin + Android SDK build. No Gradle daemon and no system-wide SDK settings.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
export MC="${MC:-$HOME/.cache/mathbank-link}"
export JAVA_HOME="${JAVA_HOME:-/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home}"
export ANDROID_HOME="${ANDROID_HOME:-$MC/sdk}"
export ANDROID_NDK_HOME="${ANDROID_NDK_HOME:-$ANDROID_HOME/ndk/28.2.13676358}"
export GOPATH="${GOPATH:-$MC/gopath}" GOCACHE="${GOCACHE:-$MC/go-cache}"
export PATH="$MC/go/bin:$MC/bin:$JAVA_HOME/bin:$ANDROID_HOME/build-tools/35.0.0:$PATH"
export ANDROID_USER_HOME="$MC/android"
export GOMAXPROCS=8
sdk="$ANDROID_HOME/platforms/android-35/android.jar"
std="$MC/kotlin/kotlin-stdlib-2.2.21.jar"
qr="$MC/download/zxing.jar"
tags=ts_omit_logtail,ts_omit_portmapper
ldflags="-s -w -buildid="
variant=phone
name=MathBank-Link
if [ "${1:-}" = lab ]; then
  variant=lab
  name=MathBank-Lab
  tags="$tags,linklab"
  read -r port root < <(python3 -c 'import json; v=json.load(open("build/lab/runtime.json")); print(v["port"],v["root"])')
  ldflags="$ldflags -X mathbank.local/link/mobile.labPort=$port -X mathbank.local/link/mobile.labRoot=$root"
fi
out="$PWD/build/$variant"
mkdir -p "$out"
work=$(mktemp -d /tmp/mathbank-android.XXXXXXXX)
mkdir -p "$out" "$work"/{dex,classes,res/drawable-nodpi,lib/arm64-v8a,assets}
trap 'python3 -c "import shutil,sys;shutil.rmtree(sys.argv[1])" "$work"' EXIT
# gomobile generates a Go module replacement with the absolute source path.
# -trimpath alone cannot remove it from dependency metadata.
mkdir -p "$work/source/mobile" "$work/source/internal/tail"
mkdir -p "$work/source/internal/lan"
cp internal/lan/{lan,eligible_unix}.go "$work/source/internal/lan/"
cp go.mod go.sum "$work/source/"
cp internal/tail/tail.go "$work/source/internal/tail/"
cp mobile/{net_android,lan,transport,production}.go "$work/source/mobile/"
if [ "$variant" = lab ]; then cp mobile/lab.go "$work/source/mobile/"; fi
(
  cd "$work/source"
  gomobile bind -target=android/arm64 -androidapi 26 -tags "$tags" -trimpath -ldflags="$ldflags" -o "$out/link.aar" ./mobile
)
unzip -p "$out/link.aar" classes.jar > "$work/bridge.jar"
unzip -p "$out/link.aar" jni/arm64-v8a/libgojni.so > "$work/lib/arm64-v8a/libgojni.so"
if LC_ALL=C grep -aFq "$HOME/" "$work/lib/arm64-v8a/libgojni.so"; then
  echo "Private build path detected" >&2
  exit 1
fi
cp -R android/res/. "$work/res"
cp web/phone/logo.png "$work/res/drawable-nodpi/logo.png"
bash scripts/math.sh
python3 -B scripts/license_bundle.py android "$work/assets/licenses.json" \
  --binary "$work/lib/arm64-v8a/libgojni.so" --kotlin "$std" --zxing "$qr" --ndk "$ANDROID_NDK_HOME"
cp web/phone/{app.js,about.js,about.css,bank.js,bank.css,fold.js,fold.css,crop.js,crop.css,ui.css,index.html,logo.png} "$work/assets/"
cp -R web/phone/math "$work/assets/"
cp android/AndroidManifest.xml "$work/AndroidManifest.xml"
if [ "$variant" = lab ]; then
  sed -i '' 's/package="local.mathbank.link"/package="local.mathbank.link.lab"/;s/label="MathBank Link"/label="MathBank Lab"/' "$work/AndroidManifest.xml"
fi
java -cp "$MC/kotlin/*" org.jetbrains.kotlin.cli.jvm.K2JVMCompiler -no-stdlib -no-reflect -jvm-target 1.8 \
  -classpath "$sdk:$std:$work/bridge.jar:$qr" -d "$work/classes" android/src/*.kt
jar cf "$work/app.jar" -C "$work/classes" .
java -cp "$MC/download/r8.jar" com.android.tools.r8.D8 --release --min-api 26 --lib "$sdk" --output "$work/dex" "$work/app.jar" "$work/bridge.jar" "$std" "$qr"
aapt2 compile --dir "$work/res" -o "$work/resources.zip"
aapt2 link -I "$sdk" --manifest "$work/AndroidManifest.xml" -A "$work/assets" -o "$work/unsigned.apk" "$work/resources.zip"
(cd "$work" && cp dex/classes*.dex . && zip -q unsigned.apk classes*.dex lib/arm64-v8a/libgojni.so)
zipalign -P 16 -f 4 "$work/unsigned.apk" "$work/aligned.apk"
# A private, persistent local signing key. Never place it in the workspace or APK.
keys="$HOME/Library/Application Support/MathBank Link Build"
mkdir -p "$keys"
if [ ! -e "$keys/debug.p12" ];then
  openssl rand -hex 24 >"$keys/password"
  keytool -genkeypair -keystore "$keys/debug.p12" -storetype PKCS12 -storepass:file "$keys/password" \
    -alias link -keyalg RSA -keysize 3072 -validity 3650 -dname "CN=MathBank Link Local Prototype" -noprompt
fi
apksigner sign --v4-signing-enabled false --ks "$keys/debug.p12" --ks-pass "file:$keys/password" --ks-key-alias link --out "$work/app.apk" "$work/aligned.apk"
apksigner verify --verbose "$work/app.apk"
zipalign -P 16 -c 4 "$work/app.apk"
mv "$work/app.apk" "$out/$name.apk"
ls -lh "$out/$name.apk"

"""Verify the two private prototype builds and stage only the user-facing files."""
from pathlib import Path
import argparse
import hashlib
import os
import plistlib
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zipfile
import license_bundle

repo=Path(__file__).resolve().parents[1]
cache=Path(os.environ.get("MC","~/.cache/mathbank-link")).expanduser()
tools=Path(os.environ.get("ANDROID_HOME", cache/"sdk"))/"build-tools/35.0.0"
base=repo/"build"
app="MathBank Link.app"
apk="MathBank-Link.apk"

def check_classes(install):
    """A new Java library or native bridge needs an attribution review."""
    packages=("Lcom/google/zxing/", "Lkotlin/", "Lgo/", "Lmobile/", "Llocal/mathbank/link/")
    dump=subprocess.check_output([tools/"dexdump",install])
    classes=re.findall(rb"Class descriptor\s*:\s*'([^']+)'",dump)
    seen=set()
    for value in classes:
        name=value.decode("ascii")
        prefix=next((p for p in packages if name.startswith(p)),None)
        if not prefix:
            raise RuntimeError(f"Review new DEX package and license: {name}")
        seen.add(prefix)
    if seen!=set(packages):
        raise RuntimeError("Unexpected set of Android dependencies")

def check_notices(z):
    """Regenerate the notices from the final native library, not from a sample list."""
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"libgojni.so"
        path.write_bytes(z.read("lib/arm64-v8a/libgojni.so"))
        expected=license_bundle.android(path)
    if license_bundle.encode(expected)!=z.read("assets/licenses.json"):
        raise RuntimeError("Incorrect APK licenses or module versions")
    if license_bundle.encode(license_bundle.common())!=(repo/"web/phone/licenses.json").read_bytes():
        raise RuntimeError("Update the browser's license catalog")
    return license_bundle.plain([expected["project"],*expected["items"]])

def package_check(bundle,install):
    env=os.environ.copy()
    env.setdefault("JAVA_HOME","/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home")
    if bundle:
        subprocess.run(["codesign","--verify","--deep","--strict",bundle],check=True)
    subprocess.run([tools/"apksigner","verify",install],check=True,env=env)
    subprocess.run([tools/"zipalign","-P","16","-c","4",install],check=True)
    check_classes(install)
    attrs=subprocess.check_output([tools/"aapt","dump","badging",install],env=env,text=True)
    assert "package: name='local.mathbank.link'" in attrs and "native-code: 'arm64-v8a'" in attrs
    assert "BIND_VPN_SERVICE" not in attrs and "application-debuggable" not in attrs
    # Android is distributed independently of the retired standalone Mac app.
    manifest=ET.parse(repo/"android/AndroidManifest.xml").getroot()
    ns="{http://schemas.android.com/apk/res/android}"
    for key in ("versionName","versionCode"):
        assert f"{key}='{manifest.attrib[ns+key]}'" in attrs
    assert "android.permission.FOREGROUND_SERVICE_CONNECTED_DEVICE" in attrs
    assert "android.permission.POST_NOTIFICATIONS" in attrs
    assert "REQUEST_IGNORE_BATTERY_OPTIMIZATIONS" not in attrs and "RECEIVE_BOOT_COMPLETED" not in attrs
    with zipfile.ZipFile(install) as z:
        files=set(z.namelist())
        assert not z.testzip()
        assert not any(x.endswith((".jks",".p12",".sqlite",".key",".db",".pem",".state",".env")) for x in files)
        assets=repo/"web/phone"
        expected={"app.js","about.js","about.css","bank.js","bank.css","fold.js","fold.css","crop.js","crop.css","ui.css","index.html","logo.png","math/katex.min.js","math/katex.min.css"}
        expected.update("math/stix/"+x for x in license_bundle.STIX_ASSETS)
        expected.update("math/fonts/"+x.name for x in (repo.parent/"static/lib/katex/fonts").glob("*.woff2"))
        assert len(files)==len(z.namelist())
        assert {x for x in files if x.startswith("lib/") or x.endswith(".so")}=={"lib/arm64-v8a/libgojni.so"}
        assert {x for x in files if x.startswith("assets/")}=={"assets/"+x for x in expected}|{"assets/licenses.json"}
        notices=check_notices(z)
        for x in expected:
            assert (assets/x).read_bytes()==z.read("assets/"+x)
        assert b"benchObserve" not in z.read("assets/app.js")
        for dex in (name for name in files if name.endswith(".dex")):
            code=z.read(dex)
            assert b"setWebContentsDebuggingEnabled" not in code and b"MBRun" not in code
        android=z.read("lib/arm64-v8a/libgojni.so")
    binaries=[android]
    if bundle:
        info=plistlib.loads((bundle/"Contents/Info.plist").read_bytes())
        assert info==plistlib.loads((repo/"macos/Info.plist").read_bytes())
        allowed={"Contents/Info.plist","Contents/_CodeSignature/CodeResources","Contents/MacOS/MathBankLink",
                 "Contents/MacOS/MathBankPrivateNode","Contents/Resources/AppIcon.icns"}
        assert {p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_file()}==allowed
        binaries.extend((bundle/"Contents/MacOS"/name).read_bytes() for name in ("MathBankPrivateNode","MathBankLink"))
    for blob in binaries:
        for marker in (b"mobile-test.ts.net",b"mathbank.local/link/mobile.labRoot",b"mathbank.local/link/mobile.labPort",b"MB_SMOKE_HOME",
                       b"__localToken",b"X-Local-Token",b"/api/shutdown",str(Path.home()).encode()):
            if marker in blob:
                raise RuntimeError("Unexpected private or lab data in executable")
    print("Package identity, assets, signing, alignment and private-data checks passed.")
    print("APK SHA-256",hashlib.sha256(install.read_bytes()).hexdigest())
    return notices

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--stage",action="store_true")
    parser.add_argument("--phone-only",action="store_true",help="Leave the historical standalone Mac assistant unchanged")
    args=parser.parse_args()
    package_check(None if args.phone_only else base/"mac"/app,base/"phone"/apk)
    if args.stage:
        dest=base/"试用"
        dest.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as td:
            tmp=Path(td)
            shutil.copy2(base/"phone"/apk,tmp/apk)
            if not args.phone_only:
                subprocess.run(["ditto",base/"mac"/app,tmp/app],check=True)
                helper=tmp/app/"Contents/MacOS/MathBankPrivateNode"
                credits=license_bundle.common()["items"]+license_bundle.go_notices(helper)
                (tmp/"Mac-THIRD-PARTY-NOTICES.txt").write_bytes(license_bundle.plain(credits))
            notices=package_check(None if args.phone_only else tmp/app,tmp/apk)
            if not args.phone_only:
                if (dest/app).exists():
                    if not (dest/app/"Contents/MacOS/MathBankPrivateNode").is_file() or (dest/app).is_symlink():
                        raise RuntimeError("Unrecognized output bundle")
                    (dest/app).rename(tmp/"previous.app")
                try:
                    (tmp/app).replace(dest/app)
                except BaseException:
                    if (tmp/"previous.app").exists():
                        (tmp/"previous.app").rename(dest/app)
                    raise
                (tmp/"Mac-THIRD-PARTY-NOTICES.txt").replace(dest/"Mac-THIRD-PARTY-NOTICES.txt")
            (tmp/"Android-THIRD-PARTY-NOTICES.txt").write_bytes(notices)
            (tmp/"Android-THIRD-PARTY-NOTICES.txt").replace(dest/"Android-THIRD-PARTY-NOTICES.txt")
            (tmp/apk).replace(dest/apk)
            shutil.copy2(repo/"试用说明.md",dest/"试用说明.md")
            shutil.copy2(repo/"连接方案评估.md",dest/"连接方案评估.md")
            shutil.copy2(repo/"首次连接与日常使用.md",dest/"首次连接与日常使用.md")
        checked=package_check(None if args.phone_only else dest/app,dest/apk)
        assert (dest/"Android-THIRD-PARTY-NOTICES.txt").read_bytes()==checked

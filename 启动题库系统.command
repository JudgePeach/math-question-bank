#!/bin/bash
# Bootstrap with macOS tools only. Never use the system Python or change PATH.
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P) || exit 1
cd "$SCRIPT_DIR" || exit 1
unset PYTHONHOME PYTHONPATH __PYVENV_LAUNCHER__

VENV_PYTHON="$SCRIPT_DIR/venv/bin/python"
RUNTIME_DIR="$SCRIPT_DIR/.system_generated/runtime"
PYTHON_VERSION=3.15.3
BUILD=20261215

select_runtime() {
    local machine
    machine=$(/usr/bin/uname -m)
    # A Terminal opened with Rosetta can report x86_64 on Apple silicon.
    if [ "$machine" = x86_64 ] && [ "$(/usr/sbin/sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ]; then
        machine=arm64
    fi
    case "$machine" in
        arm64)
            ARCH=aarch64
            SHA256=84b278fa787bc1df60ca98b94e717170ac663718e63e0babaa5777d152578646 ;;
        x86_64)
            ARCH=x86_64
            SHA256=db6b7cd50c3ef04829f2d188d1ca78c4c3a5779f3dc9818229d83d08686ad198 ;;
        *) echo "暂不支持此 Mac 的处理器类型：$machine" >&2; return 1 ;;
    esac
    RUNTIME="$RUNTIME_DIR/cpython-$PYTHON_VERSION-$BUILD-$ARCH"
    PYTHON_BIN="$RUNTIME/bin/python3"
}

runtime_works() {
    [ -x "$1" ] && "$1" -IB -c '
import ensurepip, sqlite3, ssl, sys, venv
raise SystemExit(".".join(map(str, sys.version_info[:3])) != sys.argv[1])
' "$PYTHON_VERSION" >/dev/null 2>&1
}

install_runtime() (
    umask 077
    # flock on the inherited descriptor stays held by this subshell, even
    # after Perl exits. macOS versions before 15 do not include lockf(1).
    /usr/bin/perl -e 'alarm 600; flock(STDIN, 2) or die "$!"' <&9 || {
        echo "无法取得安装锁。若另一窗口正在准备 Python，请等待它完成。" >&2
        exit 1
    }
    runtime_works "$PYTHON_BIN" && exit 0
    stage=$(/usr/bin/mktemp -d "$RUNTIME_DIR/.python.XXXXXXXX") || exit 1
    trap '/bin/rm -rf -- "$stage"' EXIT
    trap 'exit 1' HUP INT TERM
    archive="$stage/python.tar.gz"
    url="https://github.com/astral-sh/python-build-standalone/releases/download/$BUILD/cpython-$PYTHON_VERSION%2B$BUILD-$ARCH-apple-darwin-install_only_stripped.tar.gz"
    echo "首次启动或修复环境，正在下载题库专用 Python ${PYTHON_VERSION}（约 25 MB）…"
    /usr/bin/curl -q --fail --location --show-error --progress-bar \
        --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 240 \
        --retry 2 --retry-max-time 240 --output "$archive" "$url" || {
        echo "下载 Python 失败，请检查能否访问 GitHub，联网后重新双击启动器。" >&2
        exit 1
    }
    digest=$(/usr/bin/shasum -a 256 < "$archive") || exit 1
    if [ "${digest%% *}" != "$SHA256" ]; then
        echo "Python 安装包校验失败，已停止安装。请检查网络后重试。" >&2
        exit 1
    fi
    echo "正在解压并检查 Python…"
    /usr/bin/tar -xzf "$archive" -C "$stage" && runtime_works "$stage/python/bin/python3" || {
        echo "无法解压或运行 Python，请检查磁盘空间和 macOS 版本。" >&2
        exit 1
    }
    # Only replace a broken cache after the new interpreter has run.
    if [ -e "$RUNTIME" ] || [ -L "$RUNTIME" ]; then
        /bin/mv "$RUNTIME" "$stage/previous" || exit 1
    fi
    if ! /bin/mv "$stage/python" "$RUNTIME"; then
        [ ! -e "$stage/previous" ] || /bin/mv "$stage/previous" "$RUNTIME"
        exit 1
    fi
)

find_supported_python() {
    if [ -x "$VENV_PYTHON" ] && "$VENV_PYTHON" -B -m scripts.local_launcher --check-mac-venv >/dev/null 2>&1; then
        PYTHON_BIN="$VENV_PYTHON"
        return 0
    fi
    select_runtime || return 1
    runtime_works "$PYTHON_BIN" && return 0
    /bin/mkdir -p "$RUNTIME_DIR" || return 1
    install_runtime 9<>"$RUNTIME_DIR/python-install.lock"
}

if find_supported_python; then
    "$PYTHON_BIN" -B -m scripts.local_launcher
    LAUNCHER_EXIT=$?
else
    echo "题库的 Python 环境尚未就绪。请确认题库已完整解压，所在目录允许写入。" >&2
    LAUNCHER_EXIT=1
fi
if [ "$LAUNCHER_EXIT" -ne 0 ] && [ -t 0 ] && [ "$MATHBANK_NO_PAUSE" != "1" ]; then
    read -r -n 1 -p "按任意键退出..." _unused
    echo ""
fi
exit "$LAUNCHER_EXIT"

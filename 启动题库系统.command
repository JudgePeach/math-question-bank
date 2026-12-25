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

choose_python_source() {
    local choice
    echo "选择 Python 下载源（本次启动有效）"
    echo "  1 自动切换   2 GitHub 官方   3 npmmirror   4 南京大学"
    echo "  5 自定义 HTTPS 镜像   6 离线安装包   0 退出"
    while IFS= read -r -p "输入编号并回车 [1]：" choice; do
        case "$choice" in
            1|"") source_id=auto ;;
            2) source_id=github ;;
            3) source_id=npmmirror ;;
            4) source_id=nju ;;
            5)
                echo "输入镜像根地址，启动器会追加 /$BUILD/文件名。请勿填写账号、密钥或查询参数。"
                IFS= read -r -p "HTTPS 地址：" source_id || return 1 ;;
            6) source_id=offline ;;
            0) exit 130 ;;
            *) continue ;;
        esac
        return 0
    done
    return 1
}

fetch_python() {
    local source="$1" base label digest
    case "$source" in
        github) label="GitHub 官方"; base="https://github.com/astral-sh/python-build-standalone/releases/download" ;;
        npmmirror) label=npmmirror; base="https://registry.npmmirror.com/-/binary/python-build-standalone" ;;
        nju) label=南京大学; base="https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone" ;;
        offline)
            echo "正在读取 离线安装包/$filename"
            [ -f "$offline_archive" ] && /bin/cp "$offline_archive" "$archive" || return 1 ;;
        *)
            if ! [[ "$source" =~ ^https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~%+/-]*)?$ ]]; then
                echo "下载源无效，请使用不含凭据和查询参数的 HTTPS 镜像根地址。" >&2
                return 1
            fi
            label="自定义镜像"; base="${source%/}" ;;
    esac
    if [ "$source" != offline ]; then
        echo "正在从「${label}」下载 Python，右侧 Current Speed 为当前速度（字节/秒）…"
        # curl's full meter includes bytes, transfer rate and estimated time.
        /usr/bin/curl -q --fail --location --show-error --globoff \
            --proto '=https' --proto-redir '=https' --connect-timeout 10 --max-time 240 \
            --speed-limit 1024 --speed-time 20 --max-filesize 33554432 \
            --output "$archive" "$base/$BUILD/${filename/+/%2B}" || return 1
    fi
    digest=$(/usr/bin/shasum -a 256 < "$archive") || return 1
    if [ "${digest%% *}" != "$SHA256" ]; then
        echo "Python 安装包校验失败，已拒绝该文件。" >&2
        return 1
    fi
}

get_python_archive() {
    local filename="cpython-$PYTHON_VERSION+$BUILD-$ARCH-apple-darwin-install_only_stripped.tar.gz"
    local offline_archive="$SCRIPT_DIR/离线安装包/$filename" source_id="${MATHBANK_PYTHON_SOURCE:-auto}"
    local interactive=false source
    if [ -t 0 ] && [ "$MATHBANK_NO_PAUSE" != 1 ] && [ -z "$MATHBANK_PYTHON_SOURCE" ]; then
        interactive=true
        echo "默认先用离线包，再依次尝试 GitHub、npmmirror 和南京大学。"
        if IFS= read -r -t 5 -p "按回车手动选源，5 秒后自动开始…" _unused; then
            choose_python_source || return 1
        else
            echo
        fi
    fi
    while true; do
        if [ "$source_id" = auto ]; then
            for source in offline github npmmirror nju; do
                if [ "$source" = offline ] && [ ! -f "$offline_archive" ]; then continue; fi
                fetch_python "$source" && return 0
            done
        else
            fetch_python "$source_id" && return 0
        fi
        echo "下载 Python 失败。可换源重试，或将以下原文件放入题库目录的「离线安装包」文件夹：" >&2
        echo "$filename" >&2
        [ "$interactive" = true ] && choose_python_source || return 1
    done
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
    echo "首次启动或修复环境，正在准备题库专用 Python ${PYTHON_VERSION}（约 25 MB）…"
    get_python_archive || exit 1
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
    LAUNCHER_EXIT=$?
    if [ "$LAUNCHER_EXIT" -ne 130 ]; then
        echo "题库的 Python 环境尚未就绪。请确认题库已完整解压，所在目录允许写入。" >&2
    fi
fi
if [ "$LAUNCHER_EXIT" -eq 130 ]; then exit 130; fi
if [ "$LAUNCHER_EXIT" -ne 0 ] && [ -t 0 ] && [ "$MATHBANK_NO_PAUSE" != "1" ]; then
    read -r -n 1 -p "按任意键退出..." _unused
    echo ""
fi
exit "$LAUNCHER_EXIT"

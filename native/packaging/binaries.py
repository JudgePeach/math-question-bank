"""Bounds-checked PE and Mach-O dependency inspection; does not execute binaries."""
from __future__ import annotations

import struct


class BinaryError(ValueError):
    pass


def require(ok: bool, diagnostic: str) -> None:
    if not ok:
        raise BinaryError(diagnostic)


def unpack(fmt: str, data: bytes, offset: int, end: int | None = None):
    if end is None:
        end = len(data)
    require(0 <= offset <= end <= len(data) and struct.calcsize(fmt) <= end - offset,
            "截断或超界的二进制字段")
    return struct.unpack_from(fmt, data, offset)


def name(data: bytes, start: int, end: int) -> str:
    require(0 <= start < end <= len(data), "名称范围无效")
    stop = data.find(b"\0", start, min(end, start + 1024))
    require(stop > start, "名称缺失或过长")
    try:
        s = data[start:stop].decode("ascii")
    except UnicodeDecodeError as exc:
        raise BinaryError("动态库名必须是 ASCII") from exc
    require(all(" " <= c <= "~" for c in s), "动态库名含控制字符")
    return s


def pe(data: bytes) -> dict:
    require(data[:2] == b"MZ", "文件不是 PE")
    at, = unpack("<I", data, 0x3C)
    require(0x40 <= at and data[at:at+4] == b"PE\0\0", "PE 标头无效")
    machine, count, _, _, _, opt_size, flags = unpack("<HHIIIHH", data, at + 4)
    require(machine == 0x8664 and 1 <= count <= 96 and flags & 2 and not flags & 0x2000,
            "需要 x64 Windows PE 可执行文件，不接受 DLL")
    opt = at + 24
    end = opt + opt_size
    magic, = unpack("<H", data, opt, end)
    require(magic == 0x20B, "需要 64 位 PE32+")
    subsystem, = unpack("<H", data, opt + 68, end)
    require(subsystem == 2, "Windows 双击入口必须为 GUI 子系统")
    image_base, = unpack("<Q", data, opt + 24, end)
    num_dirs, = unpack("<I", data, opt + 108, end)
    require(16 <= num_dirs <= 64 and opt + 112 + num_dirs*8 <= end, "PE 数据目录无效")
    sections = []
    for n in range(count):
        _, va, size, start = unpack("<IIII", data, end + n * 40 + 8)
        require(start + size <= len(data), "PE 节超出文件")
        if size:
            sections.append((va, va + size, start))

    def map_rva(rva: int) -> tuple[int, int]:
        found = [(raw + rva - lo, raw + hi - lo) for lo, hi, raw in sections if lo <= rva < hi]
        require(len(found) == 1, "PE 导入地址无法唯一映射")
        return found[0]

    def table(i: int, delayed: bool) -> list[str]:
        rva, size = unpack("<II", data, opt + 112 + 8*i, end)
        if rva == 0 and size == 0:
            return []
        first, limit = map_rva(rva)
        step = 32 if delayed else 20
        require(step <= size <= limit - first and size // step <= 4096, "PE 导入表大小无效")
        libs = []
        for pos in range(first, first + size-step+1, step):
            fields = unpack("<8I" if delayed else "<5I", data, pos, first + size)
            if not any(fields):
                return libs
            name_rva = fields[1] if delayed else fields[3]
            if delayed:
                require(fields[0] in (0, 1), "PE 延迟导入属性无效")
                if fields[0] == 0:
                    name_rva -= image_base
            begin, finish = map_rva(name_rva)
            lib = name(data, begin, finish).lower()
            require(lib.endswith(".dll") and not any(c in lib for c in "\\/:"),
                    "PE DLL 导入路径无效")
            libs.append(lib)
        raise BinaryError("PE 导入表缺少终止项")

    return {"format": "PE32+", "arch": "x86_64", "subsystem": "Windows GUI",
            "imports": sorted(set(table(1, False) + table(13, True))),
            "version_resource": pe_version(data, opt, end, map_rva)}


def pe_version(data, opt, opt_end, map_rva):
    rva, size = unpack("<II", data, opt + 128, opt_end)
    if rva == size == 0:
        return None
    base, limit = map_rva(rva)
    require(16 <= size <= limit-base, "PE 资源表损坏")
    bound = base + size

    def entries(offset):
        require(0 <= offset < size, "PE 资源表偏移无效")
        _, _, _, _, named, numeric = unpack("<IIHHHH", data, base + offset, bound)
        require(0 < named+numeric <= 512, "PE 资源表节点数无效")
        return [unpack("<II", data, base + offset+16+j*8, bound) for j in range(named+numeric)]

    types = [v for k,v in entries(0) if k == 16]
    if not types:
        return None
    require(len(types) == 1 and types[0] >> 31, "PE 版本资源类型无效")
    versions = set()
    for _, inner in entries(types[0] & 0x7fffffff):
        require(inner >> 31, "PE 版本资源名称无效")
        for _, leaf in entries(inner & 0x7fffffff):
            require(not leaf >> 31, "PE 版本资源语言无效")
            pos, n, _, _ = unpack("<4I", data, base+leaf, bound)
            start, mx = map_rva(pos)
            require(92 <= n <= mx-start, "PE 版本资源内容超界")
            length, value_len, kind = unpack("<HHH", data, start, start+n)
            key = "VS_VERSION_INFO".encode("utf-16le")+b"\0\0"
            require(92 <= length <= n and value_len == 52 and kind == 0 and
                    data[start+6:start+6+len(key)] == key, "不是 VS_VERSION_INFO")
            fixed = (start+6+len(key)+3) & ~3
            sig, _, major_minor, patch_build, product_mm, product_pb = unpack("<6I", data, fixed, start+length)
            require(sig == 0xfeef04bd, "固定版本资源签名无效")
            def dotted(pair):
                hi, lo = pair
                return f"{hi >> 16}.{hi & 65535}.{lo >> 16}.{lo & 65535}"
            versions.add((dotted((major_minor,patch_build)), dotted((product_mm,product_pb))))
    require(len(versions) == 1, "PE 版本资源语言间冲突")
    file, product = versions.pop()
    return {"file":file,"product":product}


def macho(data: bytes, architecture: str) -> dict:
    require(data[:4] == b"\xcf\xfa\xed\xfe", "需要单架构、小端 64 位 Mach-O；不能用 ELF/PE 冒充")
    cpu, _, kind, count, size, _, _ = unpack("<7I", data, 4)
    expected = {"x86_64": 0x01000007, "aarch64": 0x0100000C}[architecture]
    require(cpu == expected and kind == 2, "Mach-O CPU 或 executable 类型与目标不一致")
    limit = 32 + size
    require(1 <= count <= 4096 and limit <= len(data) and size >= count * 8, "Mach-O load commands 损坏")
    cursor = 32
    libs = []
    deployment = None
    for _ in range(count):
        cmd, length = unpack("<II", data, cursor, limit)
        end = cursor + length
        require(length >= 8 and end <= limit and length % 8 == 0, "Mach-O load command 无效")
        if cmd & 0x7fffffff in (0xC, 0x18, 0x1F, 0x20, 0x23):
            offset, _, _, _ = unpack("<4I", data, cursor + 8, end)
            require(24 <= offset < length, "Mach-O 库名偏移无效")
            libs.append(name(data, cursor + offset, end))
        if cmd == 0x32:  # LC_BUILD_VERSION
            plat, ver, _, ntools = unpack("<4I", data, cursor + 8, end)
            require(plat == 1 and ntools*8 <= length-24 and deployment is None,
                    "Mach-O 部署目标不是 macOS 或重复")
            deployment = ver
        elif cmd == 0x24:  # LC_VERSION_MIN_MACOSX
            ver, _ = unpack("<2I", data, cursor + 8, end)
            require(deployment is None, "Mach-O 部署目标重复")
            deployment = ver
        cursor = end
    require(cursor == limit and deployment is not None, "Mach-O 缺失 macOS 最低部署版本")
    version = f"{deployment >> 16}.{deployment >> 8 & 255}.{deployment & 255}"
    return {"format": "Mach-O64", "arch": architecture, "subsystem": "macOS",
            "minimum_os_version": version, "imports": sorted(set(libs))}


def inspect_binary(data: bytes, target: str) -> dict:
    if target == "x86_64-pc-windows-msvc":
        binary = pe(data)
    elif target in ("x86_64-apple-darwin", "aarch64-apple-darwin"):
        binary = macho(data, target.split("-")[0])
    else:
        raise BinaryError("未知目标")
    for lib in binary["imports"]:
        low = lib.lower()
        require(not any(term in low for term in ("python", "pypy", "libpyo3", "mathbank_python")),
                "二进制还依赖 Python ABI")
        if "-apple-" in target:
            require(lib.startswith(("/usr/lib/", "/System/Library/Frameworks/"))
                    and ".." not in lib.split("/"),
                    "Mach-O 间接依赖非系统路径；需要经批准的 app 内官方运行库")
    return binary

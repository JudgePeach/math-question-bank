// Bounds-checked PE/Mach-O metadata inspection. Never executes an input.
export const TARGETS = Object.freeze(["x86_64-pc-windows-msvc", "aarch64-apple-darwin", "x86_64-apple-darwin"]);
export const WIN = TARGETS[0];
export function requireCondition(ok, diagnostic) {
    if (!ok) throw new Error(diagnostic);
}

function range(bytes, at, size, end = bytes.length) {
    requireCondition(Number.isSafeInteger(at) && Number.isSafeInteger(size) &&
        0 <= at && 0 <= size && at <= end && size <= end - at && end <= bytes.length,
    "截断或超界的二进制字段");
}
const u16 = (b, at, end) => (range(b, at, 2, end), b.readUInt16LE(at));
const u32 = (b, at, end) => (range(b, at, 4, end), b.readUInt32LE(at));
function cName(b, offset, end) {
    range(b, offset, 1, end);
    const stop = b.indexOf(0, offset);
    requireCondition(stop > offset && stop < Math.min(end, offset + 1024), "名称缺失或过长");
    const raw = b.subarray(offset, stop);
    requireCondition(raw.every(byte => byte >= 32 && byte <= 126), "动态库名非 ASCII 或含控制字符");
    return raw.toString("ascii");
}
const dedupe = xs => [...new Set(xs)].sort();

function versionResource(b, opt, end, map) {
    const rva = u32(b, opt + 128, end), size = u32(b, opt + 132, end);
    if (rva === 0 && size === 0) return null;
    const [base, limit] = map(rva);
    requireCondition(size >= 16 && size <= limit - base, "PE 资源表损坏");
    const bound = base + size;
    function entries(offset) {
        requireCondition(offset >= 0 && offset < size, "PE 资源表偏移无效");
        const at = base + offset;
        const count = u16(b, at + 12, bound) + u16(b, at + 14, bound);
        requireCondition(count > 0 && count <= 512, "PE 资源表节点数无效");
        range(b, at + 16, count * 8, bound);
        return Array.from({length: count}, (_, i) => [
            u32(b, at + 16 + i * 8, bound), u32(b, at + 20 + i * 8, bound),
        ]);
    }
    const types = entries(0).filter(([kind]) => kind === 16).map(([, at]) => at);
    if (!types.length) return null;
    requireCondition(types.length === 1 && types[0] >= 0x80000000, "PE 版本资源类型无效");
    const key = Buffer.from("VS_VERSION_INFO\0", "utf16le");
    const dotted = (hi, lo) => [hi >>> 16, hi & 65535, lo >>> 16, lo & 65535].join(".");
    const versions = new Set();
    for (const [, inner] of entries(types[0] & 0x7fffffff)) {
        requireCondition(inner >= 0x80000000, "PE 版本资源名称无效");
        for (const [, leaf] of entries(inner & 0x7fffffff)) {
            requireCondition(leaf < 0x80000000, "PE 版本资源语言无效");
            range(b, base + leaf, 16, bound);
            const pos = u32(b, base + leaf, bound), len = u32(b, base + leaf + 4, bound);
            const [start, max] = map(pos);
            requireCondition(len >= 92 && len <= max - start, "PE 版本资源内容超界");
            const block = u16(b, start, start + len);
            requireCondition(block >= 92 && block <= len && u16(b, start + 2, start + len) === 52 &&
                u16(b, start + 4, start + len) === 0 && b.subarray(start + 6, start + 6 + key.length).equals(key),
            "不是 VS_VERSION_INFO");
            const fixed = Math.ceil((start + 6 + key.length) / 4) * 4;
            range(b, fixed, 52, start + block);
            requireCondition(u32(b, fixed) === 0xfeef04bd, "固定版本资源签名无效");
            versions.add(dotted(u32(b, fixed + 8), u32(b, fixed + 12)) + "|" +
                dotted(u32(b, fixed + 16), u32(b, fixed + 20)));
        }
    }
    requireCondition(versions.size === 1, "PE 版本资源语言间冲突");
    const [file, product] = [...versions][0].split("|");
    return {file, product};
}

function pe(b, packageCheck) {
    requireCondition(b.subarray(0, 2).equals(Buffer.from("MZ")), "文件不是 PE");
    const at = u32(b, 0x3c);
    requireCondition(at >= 0x40 && b.subarray(at, at + 4).equals(Buffer.from("PE\0\0")), "PE 标头无效");
    range(b, at + 4, 20);
    const machine = u16(b, at + 4), count = u16(b, at + 6);
    const opt = at + 24, end = opt + u16(b, at + 20), flags = u16(b, at + 22);
    requireCondition(machine === 0x8664 && count >= 1 && count <= 96 && (flags & 2) && !(flags & 0x2000),
        "需要 x64 Windows PE 可执行文件，不接受 DLL");
    range(b, opt, end - opt);
    requireCondition(u16(b, opt, end) === 0x20b, "需要 64 位 PE32+");
    requireCondition(u16(b, opt + 68, end) === 2, "Windows 双击入口必须为 GUI 子系统");
    range(b, opt + 24, 8, end);
    const imageBase = b.readBigUInt64LE(opt + 24);
    const dirs = u32(b, opt + 108, end);
    requireCondition(dirs >= 16 && dirs <= 64 && opt + 112 + dirs * 8 <= end, "PE 数据目录无效");
    if (packageCheck) {
        requireCondition(u32(b, opt + 112 + 4 * 8, end) === 0 && u32(b, opt + 116 + 4 * 8, end) === 0,
            "拒绝把已带证书表的 Windows 文件当作未签名本地候选");
    }
    range(b, end, count * 40);
    const sections = [];
    for (let i = 0; i < count; i++) {
        const section = end + i * 40;
        const lo = u32(b, section + 12), size = u32(b, section + 16), raw = u32(b, section + 20);
        range(b, raw, size);
        if (size) sections.push({lo, hi: lo + size, raw});
    }
    const map = rva => {
        const found = sections.filter(({lo, hi}) => lo <= rva && rva < hi);
        requireCondition(found.length === 1, "PE 导入地址无法唯一映射");
        const [{lo, hi, raw}] = found;
        return [raw + rva - lo, raw + hi - lo];
    };
    function table(i, delayed) {
        const rva = u32(b, opt + 112 + 8 * i, end), size = u32(b, opt + 116 + 8 * i, end);
        if (rva === 0 && size === 0) return [];
        const [first, limit] = map(rva);
        const step = delayed ? 32 : 20;
        requireCondition(step <= size && size <= limit - first && Math.floor(size / step) <= 4096,
            "PE 导入表大小无效");
        const libs = [];
        for (let pos = first; pos <= first + size - step; pos += step) {
            const fields = Array.from({length: step / 4}, (_, j) => u32(b, pos + j * 4, first + size));
            if (fields.every(n => n === 0)) return libs;
            let libRva = fields[delayed ? 1 : 3];
            if (delayed) {
                requireCondition(fields[0] === 0 || fields[0] === 1, "PE 延迟导入属性无效");
                if (!fields[0]) libRva = Number(BigInt(libRva) - imageBase);
            }
            const [begin, finish] = map(libRva);
            const lib = cName(b, begin, finish).toLowerCase();
            requireCondition(lib.endsWith(".dll") && !/[\\/:]/.test(lib), "PE DLL 导入路径无效");
            libs.push(lib);
        }
        throw new Error("PE 导入表缺少终止项");
    }
    return {format: "PE32+", arch: "x86_64", subsystem: "Windows GUI",
        imports: dedupe([...table(1, false), ...table(13, true)]), version_resource: versionResource(b, opt, end, map)};
}

function macho(b, arch) {
    requireCondition(u32(b, 0) === 0xfeedfacf, "需要单架构、小端 64 位 Mach-O；不能用 ELF/PE 冒充");
    requireCondition(u32(b, 4) === (arch === "x86_64" ? 0x01000007 : 0x0100000c) && u32(b, 12) === 2,
        "Mach-O CPU 或 executable 类型与目标不一致");
    const count = u32(b, 16), size = u32(b, 20), limit = 32 + size;
    requireCondition(count >= 1 && count <= 4096 && limit <= b.length && size >= count * 8,
        "Mach-O load commands 损坏");
    const libs = [];
    let cursor = 32, deployment = null;
    for (let i = 0; i < count; i++) {
        const command = u32(b, cursor, limit), length = u32(b, cursor + 4, limit), end = cursor + length;
        requireCondition(length >= 8 && end <= limit && length % 8 === 0, "Mach-O load command 无效");
        if ([0xc, 0x18, 0x1f, 0x20, 0x23].includes(command & 0x7fffffff)) {
            range(b, cursor + 8, 16, end);
            const offset = u32(b, cursor + 8, end);
            requireCondition(offset >= 24 && offset < length, "Mach-O 库名偏移无效");
            libs.push(cName(b, cursor + offset, end));
        }
        if (command === 0x32) {
            range(b, cursor + 8, 16, end);
            requireCondition(u32(b, cursor + 8, end) === 1 &&
                u32(b, cursor + 20, end) * 8 <= length - 24 && deployment === null,
            "Mach-O 部署目标不是 macOS 或重复");
            deployment = u32(b, cursor + 12, end);
        } else if (command === 0x24) {
            range(b, cursor + 8, 8, end);
            requireCondition(deployment === null, "Mach-O 部署目标重复");
            deployment = u32(b, cursor + 8, end);
        }
        cursor = end;
    }
    requireCondition(cursor === limit && deployment !== null, "Mach-O 缺失 macOS 最低部署版本");
    return {format: "Mach-O64", arch, subsystem: "macOS", minimum_os_version:
        [deployment >>> 16, (deployment >>> 8) & 255, deployment & 255].join("."), imports: dedupe(libs)};
}

export function inspectBinary(bytes, target, {packageCheck = false} = {}) {
    requireCondition(Buffer.isBuffer(bytes) && TARGETS.includes(target), "未知目标或不是二进制缓冲区");
    const result = target === WIN ? pe(bytes, packageCheck) : macho(bytes, target.split("-")[0]);
    for (const dll of result.imports) {
        requireCondition(!/python|pypy|libpyo3|mathbank_python|mupdf/i.test(dll), "二进制依赖 Python ABI 或 MuPDF");
        if (target !== WIN) requireCondition((dll.startsWith("/usr/lib/") ||
            dll.startsWith("/System/Library/Frameworks/")) && !dll.split("/").includes(".."),
        "Mach-O 间接依赖非系统路径");
    }
    return result;
}

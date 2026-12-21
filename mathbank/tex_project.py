"""Read a single paper from an in-memory tree. Never run TeX or extract a ZIP."""

from __future__ import annotations

import io
import posixpath
import re
import stat
import unicodedata
import zipfile
import zlib

from .asset_security import MAX_SINGLE_IMAGE_BYTES, UploadTooLargeError, read_stream_limited
from .processing_limits import LIMITS
from .tex_helper import MAX_TEX_BYTES, decode_tex_bytes, prepare_tex_source

MAX_PROJECT_BYTES = min(LIMITS.document_upload_bytes, 64 * 1024 * 1024)
MAX_FILES = 512
MAX_INCLUDES = 512
MAX_DEPTH = 24
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif")

# Match control words, control symbols and comments in lexical order. In
# particular \\input, \% and a literal \verb|\input| must not open files.
_TOKEN = re.compile(r"\\([a-zA-Z@]+|.)|%[^\n]*")
_BODY = re.compile(r"\s*\{(document|comment|verbatim\*?|Verbatim\*?|lstlisting|minted)\}")
_FILENAME = re.compile(r'(?:\s|%[^\n]*\n)*(?:\{([^{}]+)\}|"([^"\n]+)"|([^\s\\{}%]+))')
_GRAPHIC = re.compile(r"\*?\s*(?:\[[^\]]*\]\s*)?\{([^{}]+)\}")
_GRAPHIC_PATH = re.compile(r"\s*\{((?:\s*\{[^{}]*\})+)\s*\}")
_INCLUDES = {"input", "include", "subfile", "import", "subimport"}


def _safe_name(name: str) -> str:
    name = unicodedata.normalize("NFC", name)
    if (not name or len(name) > 512 or re.search(r"[\x00-\x1f\\:]", name)
            or any(part in {"", ".", ".."} for part in name.split("/"))):
        raise ValueError("工程文件名无效，请使用工程目录内的相对路径。")
    return name


def _member(name: str) -> bool:
    return (not any(part.startswith(".") or part == "__MACOSX" for part in name.split("/"))
            and name.lower().endswith((".tex", ".md", *IMAGE_EXTENSIONS)))


def pack_folder(files) -> bytes:
    """Stable bytes for identical multipart retries, independent of upload order."""
    if not 1 <= len(files) <= MAX_FILES:
        raise ValueError(f"每个工程最多可添加 {MAX_FILES} 个文件。")
    buffer = io.BytesIO()
    paths = set()
    with zipfile.ZipFile(buffer, "w") as archive:
        for file in sorted(files, key=lambda item: item.filename or ""):
            name = _safe_name(file.filename or "")
            if name.casefold() in paths or not _member(name):
                raise ValueError(f"工程文件重复或格式不支持：{name}")
            paths.add(name.casefold())
            cap = MAX_SINGLE_IMAGE_BYTES if name.lower().endswith(IMAGE_EXTENSIONS) else MAX_TEX_BYTES
            raw = read_stream_limited(file.file, min(cap, MAX_PROJECT_BYTES - buffer.tell()))
            archive.writestr(zipfile.ZipInfo(name), raw)
            if buffer.tell() > MAX_PROJECT_BYTES:
                raise UploadTooLargeError()
    if buffer.tell() > MAX_PROJECT_BYTES:
        raise UploadTooLargeError()
    return buffer.getvalue()


def read_project(content: bytes, *, markdown=False) -> dict[str, bytes]:
    """Only read allowlisted regular files, with aggregate and per-member bounds."""
    if len(content) > MAX_PROJECT_BYTES:
        raise UploadTooLargeError()
    files = {}
    seen = set()
    total = source_bytes = 0
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if len(archive.infolist()) > MAX_FILES * 2:
                raise ValueError("ZIP 条目过多，请仅打包试卷源码和配图。")
            for entry in archive.infolist():
                if entry.orig_filename == "./":
                    continue
                name = _safe_name(entry.orig_filename.removeprefix("./").removesuffix("/"))
                mode = stat.S_IFMT(entry.external_attr >> 16)
                if mode not in (0, stat.S_IFREG, stat.S_IFDIR) or entry.flag_bits & 1:
                    raise ValueError("工程不支持符号链接、特殊文件或加密 ZIP。")
                if entry.is_dir() or not _member(name):
                    continue
                if name.lower().endswith(".tex" if markdown else ".md"):
                    continue
                if name.casefold() in seen or len(files) >= MAX_FILES:
                    raise ValueError(f"工程中有同名路径或文件数超过 {MAX_FILES}：{name}")
                seen.add(name.casefold())
                if entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                    raise ValueError("请使用普通 ZIP（存储或 Deflate 压缩）。")
                image = name.lower().endswith(IMAGE_EXTENSIONS)
                cap = min(MAX_SINGLE_IMAGE_BYTES if image else MAX_TEX_BYTES - source_bytes,
                          MAX_PROJECT_BYTES - total)
                if entry.file_size > cap:
                    raise UploadTooLargeError()
                with archive.open(entry) as stream:
                    data = read_stream_limited(stream, cap)
                total += len(data)
                if not image:
                    source_bytes += len(data)
                files[name] = data
    except (zipfile.BadZipFile, NotImplementedError, zlib.error, EOFError, UnicodeError) as exc:
        raise ValueError("无法读取工程 ZIP，请检查文件是否损坏或改用选择文件夹。") from exc
    return files


def _tokens(text):
    cursor = 0
    while match := _TOKEN.search(text, cursor):
        command, cursor = match[1], match.end()
        if command in {"verb", "Verb", "lstinline"}:
            if text[cursor:cursor + 1] == "*":
                cursor += 1
            if cursor < len(text) and not text[cursor].isspace():
                end = text.find(text[cursor], cursor + 1)
                cursor = end + 1 if end >= 0 else len(text)
        elif command in {"begin", "end"}:
            group = _BODY.match(text, cursor)
            if not group:
                continue
            cursor = group.end()
            if group[1] == "document":
                yield command, match.start(), cursor
            elif command == "begin":
                closing = re.compile(r"\\end\s*\{" + re.escape(group[1]) + r"\}").search(text, cursor)
                cursor = closing.end() if closing else len(text)
        elif command in _INCLUDES or command in {"includegraphics", "graphicspath", "includeonly", "endinput"}:
            yield command, match.start(), cursor


def _entry(sources):
    if not sources:
        raise ValueError("工程中没有 .tex 源文件。")
    mains = [name for name in sources if posixpath.basename(name).lower() == "main.tex"]
    if len(mains) == 1:
        return mains[0]
    if len(sources) == 1:
        return next(iter(sources))
    if not mains:
        mains = [name for name, source in sources.items() if any(t[0] == "begin" for t in _tokens(source))]
        if len(mains) == 1:
            return mains[0]
    raise ValueError("无法确定唯一主文件。请每卷单独选择一个工程，保留一个 main.tex。")


def _resolve(reference, bases, names, *, graphic=False):
    ref = unicodedata.normalize("NFC", reference.strip().strip('"'))
    if (not ref or len(ref) > 512 or ref.startswith("/") or re.search(r"[\x00-\x1f\\:#{}%$~]", ref)):
        raise ValueError("工程仅支持静态相对路径，请检查子文件或配图引用。")
    extensions = IMAGE_EXTENSIONS if graphic else (".tex",)
    for base in dict.fromkeys(bases):
        path = posixpath.normpath(posixpath.join(base, ref))
        if path == ".." or path.startswith("../"):
            continue
        candidates = [path] if path.lower().endswith(extensions) else [path + ext for ext in extensions]
        found = [names[candidate.casefold()] for candidate in candidates if candidate.casefold() in names]
        if len(found) > 1:
            raise ValueError(f"存在多张同名配图，请写明扩展名：{ref}")
        if found:
            return found[0]
    if graphic:
        return None
    raise ValueError(f"找不到工程内的子文件或路径越界：{ref}。请连同子目录选择完整工程。")


def prepare_tex_project(files: dict[str, bytes]):
    """Expand reachable references in place. Bound visits as well as emitted bytes."""
    sources = {name: decode_tex_bytes(raw)[0] for name, raw in files.items() if name.lower().endswith(".tex")}
    entry = _entry(sources)
    root = posixpath.dirname(entry)
    names = {name.casefold(): name for name in files}
    order, parts, images = [], [], {}
    graphic_bases = []
    size = visited_bytes = 0

    def emit(text):
        nonlocal size
        size += len(text.encode())
        if size > MAX_TEX_BYTES:
            raise ValueError("展开后的 LaTeX 源码超过文本容量上限，请分卷处理。")
        parts.append(text)

    def expand(name, stack=(), *, subfile=False, base=root):
        nonlocal visited_bytes
        if name in stack:
            raise ValueError("LaTeX 子文件循环引用：" + " → ".join((*stack, name)))
        text = sources[name]
        visited_bytes += len(text.encode())
        if len(stack) >= MAX_DEPTH or len(order) >= MAX_INCLUDES or visited_bytes > 2 * MAX_TEX_BYTES:
            raise ValueError("LaTeX 引用层级、次数或展开量超限，请拆分工程。")
        order.append(name)
        if subfile:
            start = next((end for command, _, end in _tokens(text) if command == "begin"), None)
            if start is not None:
                text = text[start:]
        offset = 0
        local = posixpath.dirname(name)
        for command, start, end in _tokens(text):
            if start < offset or command == "begin":
                continue
            if command == "endinput" or command == "end":
                emit(text[offset:end if command == "end" and not stack else start])
                return
            if command == "includeonly":
                raise ValueError("请先移除 \\includeonly，并只保留需要导入的章节引用。")
            if command == "graphicspath":
                declaration = _GRAPHIC_PATH.match(text, end)
                if declaration:
                    folders = re.findall(r"\{([^{}]*)\}", declaration[1])
                    graphic_bases[:] = [posixpath.join(base, folder) for folder in folders[:32]
                                        if not re.search(r"[:\\#]", folder) and not folder.startswith("/")]
                continue
            if command == "includegraphics":
                image = _GRAPHIC.match(text, end)
                if not image or re.search(r"[\\#]", image[1]):
                    continue
                path = _resolve(image[1], (base, local, *graphic_bases), names, graphic=True)
                # A file picker supplies flat, explicitly selected picture names.
                if not path and "/" in image[1] and ".." not in image[1].split("/") and not root:
                    path = _resolve(posixpath.basename(image[1]), ("",), names, graphic=True)
                if path:
                    images[path] = files[path]
                    emit(text[offset:image.start(1)] + path)
                    offset = image.end(1)
                continue
            arg = _FILENAME.match(text, end)
            if not arg:
                raise ValueError(f"{name} 中的 \\{command} 需要静态文件名。")
            if command != "input" and arg[1] is None:
                raise ValueError(f"{name} 中的 \\{command} 请使用花括号指定文件名。")
            ref = next(group for group in arg.groups() if group is not None)
            child_base = base
            bases = (base, local)
            if command in {"import", "subimport"}:
                arg = _FILENAME.match(text, arg.end())
                if not arg or not arg[1]:
                    raise ValueError(f"{name} 中的 \\{command} 需要目录和文件名。")
                ref = ref.rstrip("/") + "/" + arg[1]
                bases = (root,) if command == "import" else (local, base)
            elif command == "subfile":
                bases = (local, base)
            child = _resolve(ref, bases, names)
            if command in {"import", "subimport", "subfile"}:
                child_base = posixpath.dirname(child)
            emit(text[offset:start])
            if command == "include":
                emit("\n")
            expand(child, (*stack, name), subfile=command == "subfile", base=child_base)
            emit("\n")
            offset = arg.end()
        emit(text[offset:])

    expand(entry)
    combined = "".join(parts)
    if not combined.strip():
        raise ValueError("工程没有可拆题的正文。")
    prepared = prepare_tex_source(combined)
    diagnostics = prepared["diagnostics"]
    diagnostics["tex_project"] = {"entry": entry, "files": list(dict.fromkeys(order)), "visits": len(order)}
    if len(set(order)) != len(sources):
        diagnostics["warnings"].append(f"有 {len(sources) - len(set(order))} 个未引用的 TeX 文件未参与拆题。")
    return prepared, images


def check_standalone_tex(source: str):
    if any(token[0] in _INCLUDES for token in _tokens(source)):
        raise ValueError("此卷引用了子文件，请选择 LaTeX 工程文件夹或 ZIP，保留 main.tex 与子目录。")

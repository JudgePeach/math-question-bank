"""Shared XeLaTeX discovery, restricted environment and bundled templates.

No installation, tlmgr updates, database access or global PATH mutation.
"""
import os
from pathlib import Path
import platform
import shutil

from mathbank.paths import PROJECT_ROOT, TEMPLATES_DIR


def find_xelatex(environ=None):
    environment = os.environ if environ is None else environ
    executable = environment.get("MATHBANK_XELATEX_PATH", "").strip()
    directory = environment.get("MATHBANK_TEXLIVE_BIN", "").strip()
    if executable or directory:
        candidate = Path(executable) if executable else Path(directory) / ("xelatex.exe" if os.name == "nt" else "xelatex")
        if not candidate.is_absolute():
            candidate = PROJECT_ROOT / candidate
        if not candidate.is_file() or (os.name != "nt" and not os.access(candidate, os.X_OK)):
            field = "MATHBANK_XELATEX_PATH" if executable else "MATHBANK_TEXLIVE_BIN"
            raise ValueError(f"{field} 未指向可执行的 XeLaTeX，请检查配置。")
        # Do not resolve symlinks: invoking /usr/bin/xelatex as xetex selects
        # a different preloaded format on TeX Live images.
        return os.path.abspath(candidate)
    found = (shutil.which("xelatex") if environ is None
             else shutil.which("xelatex", path=environment.get("PATH", os.defpath)))
    if found:
        return found
    if platform.system() == "Darwin":
        return shutil.which("xelatex", path="/Library/TeX/texbin")
    return None


def build_restricted_tex_environment(output_dir):
    env = os.environ.copy()
    engine = find_xelatex()
    if engine:
        env["PATH"] = str(Path(engine).parent) + os.pathsep + env.get("PATH", os.defpath)
    env["openin_any"] = "p"
    env["openout_any"] = "p"
    env["shell_escape"] = "0"
    env["TEXMFOUTPUT"] = os.path.abspath(output_dir)
    return env


def stage_exam_templates(output_dir):
    """Use the application's reviewed class and companion styles consistently."""
    source = TEMPLATES_DIR / "exam-zh"
    if not (source / "exam-zh.cls").is_file():
        raise ValueError("捆绑的 exam-zh 模板缺失，请修复程序资源。")
    for path in sorted(source.iterdir()):
        if path.is_file() and path.suffix in {".cls", ".sty"}:
            shutil.copyfile(path, Path(output_dir) / path.name)


def tex_runtime_signature():
    engine = find_xelatex()
    files = [Path(engine)] if engine else []
    files.extend(sorted((TEMPLATES_DIR / "exam-zh").glob("*.*")))
    signatures = []
    for path in files:
        try:
            stat = path.stat()
            signatures.append((str(path), stat.st_size, stat.st_mtime_ns))
        except OSError:
            signatures.append((str(path), None, None))
    return repr(signatures)


def decode_tex_output(value):
    if isinstance(value, str):
        return value
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return value.decode("gb18030", errors="replace")

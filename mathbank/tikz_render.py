"""Native TikZ preview rendering shared by the app and deployment diagnostics."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid

from mathbank.processing_timeouts import TIKZ_COMPILE_TIMEOUT_SECONDS
from mathbank.tex_runtime import build_restricted_tex_environment, decode_tex_output, find_xelatex
from mathbank.tikz_circle_review import add_anchor_probes, circumcircles, review_compiled_circles, wants_circle_review
from mathbank.tikz_label_layout import review_compiled_labels


def compile_tikz_to_png(tikz_code, *, uploads_dir, url_prefix, context="", circle_review=None, label_review=None):
    engine = find_xelatex()
    if not engine:
        raise RuntimeError("未检测到 XeLaTeX，请将 TeX Live 的 bin 目录加入 PATH，或设置 MATHBANK_TEXLIVE_BIN。")
    import pymupdf as fitz

    unique_id = uuid.uuid4().hex
    requirements = circumcircles(context)
    token = "MBA" + unique_id[:12]
    instrumented = add_anchor_probes(tikz_code, requirements, token)
    tex = r"""\tracinglostchars=3
\documentclass[tikz,border=2mm]{standalone}
\usepackage[fontset=fandol]{ctex}
\usepackage{amsmath,amssymb,tikz,pgfplots}
\pgfplotsset{compat=1.16}
\usetikzlibrary{patterns,calc,positioning,intersections,arrows}
\usetikzlibrary{shapes.geometric,through,decorations.pathmorphing,arrows.meta,quotes,mindmap,shapes.symbols,shapes.arrows,automata,angles,3d,trees,shadows,shapes.callouts,decorations.pathreplacing,decorations.markings}
\begin{document}
""" + (instrumented or tikz_code) + "\n" + r"\end{document}"
    with tempfile.TemporaryDirectory(prefix="mathbank_tikz_") as directory:
        work = Path(directory)
        (work / "figure.tex").write_text(tex, encoding="utf-8")
        try:
            result = subprocess.run(
                [engine, "-no-shell-escape", "-interaction=nonstopmode", "-halt-on-error", "-file-line-error",
                 "-output-directory=.", "figure.tex"], cwd=directory,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=TIKZ_COMPILE_TIMEOUT_SECONDS,
                env=build_restricted_tex_environment(directory),
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"编译等待超过 {TIKZ_COMPILE_TIMEOUT_SECONDS} 秒，请检查绘图复杂度、循环或本地 LaTeX 状态。") from None
        log = decode_tex_output(result.stdout or b"") + decode_tex_output(result.stderr or b"")
        if (work / "figure.log").is_file():
            log += decode_tex_output((work / "figure.log").read_bytes())
        if result.returncode != 0 or "Missing character:" in log:
            errors = [line.strip() for line in log.splitlines()
                      if line.startswith("!") or "Missing character:" in line or ".tex:" in line]
            raise RuntimeError("编译错误: " + ("\n".join(errors[:6]) or "LaTeX 语法、宏包或字体错误，请检查 TeX Live 安装。"))
        pdf_path = work / "figure.pdf"
        if not pdf_path.is_file():
            raise RuntimeError("编译未生成 PDF 文件。")
        with fitz.open(pdf_path) as document:
            if len(document) != 1:
                raise RuntimeError("一幅 TikZ 插图必须生成恰好一页，请核对源码和图幅尺寸。")
            page = document[0]
            if instrumented:
                audit = review_compiled_circles(page, decode_tex_output(result.stdout or b""), token, requirements)
                if circle_review is not None:
                    circle_review.update(audit)
            elif circle_review is not None and (requirements or wants_circle_review(tikz_code)):
                circle_review.update(status="unverified", message="圆未能与题设中的已知点绑定，请核对预览。")
            if label_review is not None:
                label_review["layout"] = review_compiled_labels(page, tikz_code, suggest=label_review["suggest"])
            page.get_pixmap(dpi=150).save(work / "figure.png")
        filename = f"tikz_{unique_id}.png"
        destination = Path(uploads_dir) / filename
        shutil.copy2(work / "figure.png", destination)
        return f"/{str(url_prefix).strip('/')}/{filename}"

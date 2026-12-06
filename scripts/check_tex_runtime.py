"""Offline TeX deployment checks; all generated material uses isolated storage."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def main(argv=None):
    parser = argparse.ArgumentParser(description="检查 XeLaTeX；--smoke 实编译三种试卷、TikZ 和 Word 公式回退，不读写正式题库。")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--require-year", type=int)
    parser.add_argument("--output", type=Path, help="可选：保留合成 PDF/PNG 以便人工检查")
    parser.add_argument("--_isolated-worker", action="store_true", help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    if not arguments._isolated_worker:
        from mathbank.paths import ENV_FILE, PROJECT_ROOT
        from mathbank.server_config import launch_setting
        environment = os.environ.copy()
        # Read only TeX discovery fields, not AI credentials or library data.
        for name in ("MATHBANK_XELATEX_PATH", "MATHBANK_TEXLIVE_BIN"):
            value = launch_setting(name, env_file=ENV_FILE)
            if value is not None:
                environment[name] = value
        command = [sys.executable, "-B", "-m", "scripts.check_tex_runtime", "--_isolated-worker"]
        if arguments.smoke:
            command.append("--smoke")
        if arguments.require_year:
            command.extend(["--require-year", str(arguments.require_year)])
        if arguments.output:
            command.extend(["--output", str(arguments.output.resolve())])
        return subprocess.call(command, cwd=PROJECT_ROOT, env=environment)
    # Do this before importing paths/domain modules. Even source declarations
    # are restricted to bundled public resources, never machine-local records.
    with tempfile.TemporaryDirectory(prefix="mathbank_texcheck_") as directory:
        os.environ["MATHBANK_DATA_DIR"] = directory
        from mathbank.tex_runtime import find_xelatex, decode_tex_output
        from mathbank.processing_timeouts import RUNTIME_PROBE_TIMEOUT_SECONDS
        try:
            engine = find_xelatex()
            if not engine:
                raise ValueError("未检测到 XeLaTeX，请配置 PATH 或 MATHBANK_TEXLIVE_BIN。")
            version = subprocess.run([engine, "--version"], capture_output=True,
                                     timeout=RUNTIME_PROBE_TIMEOUT_SECONDS, check=True)
            version_line = decode_tex_output(version.stdout).splitlines()[0]
            year = re.search(r"TeX Live (\d{4})", version_line)
            if arguments.require_year and (not year or int(year[1]) != arguments.require_year):
                raise ValueError(f"需要 TeX Live {arguments.require_year}，当前引擎版本不匹配。")
            report = {"engine": version_line, "texlive_year": int(year[1]) if year else None}
            if arguments.smoke:
                report.update(_smoke(Path(directory), arguments.output))
            print(json.dumps({"status": "ok", **report}, ensure_ascii=False))
            return 0
        except Exception as exc:
            print(json.dumps({"status": "error", "message": str(exc)}, ensure_ascii=False))
            return 1


def _smoke(work, output):
    import pymupdf
    from PIL import Image
    from mathbank.paper_helper import build_latex_document, build_answer_sheet_latex, compile_tex_to_pdf
    from mathbank.tikz_render import compile_tikz_to_png
    from mathbank.word_export_helper import _formula_fallback_png

    target = output.resolve() if output else work / "results"
    target.mkdir(parents=True, exist_ok=True)
    diagram = r"\begin{tikzpicture}\draw[thick] (0,0)--(2,0)--(1,1.5)--cycle;\node at (1,-.3){中文三角形};\end{tikzpicture}"
    items = [{"question": {"id": 1, "question_type": "single_choice", "content":
              r"已知 $\iu^2=-1$，求 $\frac{1}{2}+\frac{1}{2}$。\begin{choices}\item $0$\item $1$\item $2$\item $3$\end{choices}",
              "answer_markdown": "答案为 $1$。"}, "score": 5},
             {"question": {"id": 2, "question_type": "detailed_answer", "content":
              r"在 $\parallelogram ABCD$ 中，圆弧 $\wideparen{AB}$，$\ang{30}$，$20\celsius$，$5\permil$。" + diagram,
              "answer_markdown": r"计算 $\sfrac{1}{2}$。"}, "score": 10},
             {"question": {"id": 3, "question_type": "fill_in_blank", "content":
              r"数学中文标点 $x，y；z：w、v。$；$x_{，}+y^{；}+\frac{a，b}{c：d}$；"
              r"$\left（\frac{x}{y}\right）+\text{（中文，条件）}$；结果\fillin后继续。",
              "answer_markdown": r"$a，b；c：d、e。$"}, "score": 5}]
    pdfs = {}
    for paper_type in ("exam", "quiz", "exam_19"):
        print(f"[TeX smoke] {paper_type}", flush=True)
        tex = build_latex_document("数学编译验证", "合成样例", paper_type, items,
                                   include_answers=True, show_secret=False, show_notice=False)
        pdf, log = compile_tex_to_pdf(tex)
        if not pdf:
            raise ValueError(f"{paper_type} 实编译失败：{log[-6000:]}")
        (target / f"{paper_type}.pdf").write_bytes(pdf)
        with pymupdf.open(stream=pdf, filetype="pdf") as document:
            if not len(document) or "数学" not in "".join(page.get_text() for page in document):
                raise ValueError(f"{paper_type} PDF 正文或中文字体验证失败。")
            if any(not page.get_fonts() for page in document):
                raise ValueError(f"{paper_type} PDF 缺少字体。")
            pdfs[paper_type] = len(document)
            document[0].get_pixmap(matrix=pymupdf.Matrix(1.2, 1.2)).save(target / f"{paper_type}.png")
    print("[TeX smoke] answer-sheet / TikZ / Word fallback", flush=True)
    sheet, log = compile_tex_to_pdf(build_answer_sheet_latex("数学编译验证", "", items))
    if not sheet:
        raise ValueError("答题卡编译失败：" + log[-6000:])
    (target / "answer-sheet.pdf").write_bytes(sheet)
    rendered = compile_tikz_to_png(diagram, uploads_dir=target, url_prefix="static/uploads")
    with Image.open(target / rendered.rsplit("/", 1)[-1]) as image:
        if min(image.size) < 10:
            raise ValueError("TikZ 预览没有有效图幅。")
    fallback = _formula_fallback_png(r"\frac{1}{2}+\text{中文}")
    if not fallback:
        raise ValueError("Word 公式 PNG 回退编译失败。")
    (target / "word-formula.png").write_bytes(fallback)
    return {"pdf_pages": pdfs, "answer_sheet": True, "tikz_png": True, "word_formula_png": True}


if __name__ == "__main__":
    raise SystemExit(main())

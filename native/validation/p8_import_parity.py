"""Regenerate/check source-upload contract fixtures using frozen source, no application startup.

    python -I -B native/validation/p8_import_parity.py [--write]
    cargo test --manifest-path native/Cargo.toml -p mathbank-document --test p8_import_sources --offline

Only pure functions archived from the baseline are imported. No TeX execution,
model transport, application database, or project settings are involved.
"""
import argparse
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

REVISION = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
ROOT = Path(__file__).resolve().parents[2]
GOLDEN = ROOT / "native/crates/document/tests/p8_import_golden.json"
CASES = [
    ("markdown", "utf-8-sig", "# **测试卷**\r\n1. 读数 20%，求 $x$。\r\n![曲线](figs/curve.png)\r\n"),
    ("markdown", "gb18030", "阶段检测\n=========\n\n1. 已知 $x$，求值。\n"),
    ("markdown", "utf-16", "~~~md\n# 示例\n![假](fake.png)\n~~~\n# 正文\n1. 求值。"),
    ("markdown", "utf-8", '1. 求值。\n    ![续行](figs/actual.png "图")\n\n```md\n![示例](ignore.png)\n```\n'),
    ("tex", "utf-16", r"\title{\textbf{测试卷}}\begin{document}\question 已知 $x+1$。\end{document}"),
    ("tex", "gb18030", r"""\documentclass{exam}
% comment
\newcommand{\R}{\mathbb{R}}
\newcommand{\abs}[1]{\left|#1\right|}
\title{\textbf{阶段检测}}
\begin{document}
\question 已知 $x\in\R$，求 $\abs{x}$。
\begin{choices}\choice 1 \CorrectChoice 2\end{choices}
\question 如图\includegraphics[width=3cm]{figs/curve.png}。
\begin{tabular}{cc}甲&乙\\1&2\end{tabular}
\end{document}"""),
    ("tex", "utf-8", "\\newcommand{\\pair}[2]{(#1,#2)}\n\\begin{document}\n\\question $\\pair{a}{b}$。\n\\input{extra}\n\\end{document}"),
    ("tex", "utf-8", "\\begin{enumerate}\n\\item $x$\n\\begin{enumerate}\\item $a$\\end{enumerate}\n\\item $y$\n\\end{enumerate}"),
]
CODE = """import sys,json,base64
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from mathbank.markdown_helper import decode_and_prepare_markdown
from mathbank.tex_helper import decode_and_prepare_tex
assert Path(decode_and_prepare_tex.__code__.co_filename).resolve().is_relative_to(Path(sys.argv[1]).resolve())
out=[]
for fmt,b64 in json.load(sys.stdin):
    v=(decode_and_prepare_markdown if fmt=='markdown' else decode_and_prepare_tex)(base64.b64decode(b64))
    out.append({'format':fmt,'base64':b64,'response':{'status':'success',**{k:v[k] for k in ('source','title','diagnostics')}}})
print(json.dumps(out,ensure_ascii=True))
"""


def run():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="mathbank-frozen-source-") as tmp:
        pkg = Path(tmp) / "mathbank"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        for name in ("markdown_helper", "tex_helper", "content_locks", "question_assets", "processing_limits"):
            (pkg / (name + ".py")).write_bytes(subprocess.check_output(
                ["git", "show", f"{REVISION}:mathbank/{name}.py"], cwd=ROOT))
        inputs = [(f, base64.b64encode(s.encode(enc)).decode("ascii")) for f, enc, s in CASES]
        env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "HOME"}}
        rows = json.loads(subprocess.check_output(
            [sys.executable, "-I", "-B", "-c", CODE, tmp], cwd=tmp, env=env,
            input=json.dumps(inputs).encode("ascii")))
    output = {"source_commit": REVISION, "cases": rows}
    if args.write:
        GOLDEN.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    assert json.loads(GOLDEN.read_text(encoding="utf-8")) == output
    print(f"Verified {len(rows)} frozen source-upload responses ({REVISION[:12]}).")


if __name__ == "__main__":
    run()

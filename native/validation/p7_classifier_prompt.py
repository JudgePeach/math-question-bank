"""Freeze/check a synthetic conservative system prompt using the original pure builders."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
REV = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
GOLDEN = ROOT / "native/crates/api/src/library/classify_native/prompt_fixture.json"


def git(name):
    return subprocess.check_output(["git", "show", f"{REV}:mathbank/{name}"], cwd=ROOT)


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--write", action="store_true")
    options = args.parse_args()
    data = {"tree": {"乙": {"章": ["项'a", '项"b', "<MB_KNOWLEDGE_PROMPT>"]}, "甲": {"结": []}},
            "points": [{"code": "1097", "name": "二次函数零点与一元二次方程解的关系", "aliases": ["图像"]},
                       {"code": "local:test", "name": "<MB_VERIFIED_BOUNDARY_NOTES>", "original_name": "非替换", "aliases": []}]}
    with tempfile.TemporaryDirectory(prefix="mathbank-frozen-prompt-") as tmp:
        pkg = Path(tmp) / "mathbank"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        for name in ("knowledge_prompt_profiles", "knowledge_annotation_guidance"):
            (pkg / (name + ".py")).write_bytes(git(name + ".py"))
        (pkg / "paths.py").write_text("from pathlib import Path\nKNOWLEDGE_PROMPT_PROFILES_DIR=Path(__file__).parent\n", encoding="utf-8")
        for name in ("conservative_knowledge.v1.txt", "conservative_classification.v1.txt"):
            (pkg / name).write_bytes(git("resources/knowledge_prompt_profiles/" + name))
        # Import the exact pure renderer without importing the whole application.
        tree = ast.parse(git("prompts.py").decode("utf-8"))
        render = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "build_curriculum_text")
        (pkg / "render.py").write_text(ast.unparse(render), encoding="utf-8")
        code = """import json,sys,hashlib
sys.path.insert(0,sys.argv[1])
from mathbank.knowledge_prompt_profiles import build_conservative_knowledge_prompt, build_conservative_classification_prompt
from mathbank.render import build_curriculum_text
d=json.load(sys.stdin)
s=build_conservative_classification_prompt(build_curriculum_text(d["tree"]),build_conservative_knowledge_prompt(d["points"]))
print(hashlib.sha256(s.encode()).hexdigest())"""
        env = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "HOME"}}
        data["system_sha256"] = subprocess.check_output([sys.executable, "-I", "-B", "-c", code, tmp],
            input=json.dumps(data).encode("ascii"), cwd=tmp, env=env).decode().strip()
    data["source_revision"] = REV
    if options.write:
        GOLDEN.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    assert json.loads(GOLDEN.read_text(encoding="utf-8")) == data
    print("Verified frozen classifier system prompt:", data["system_sha256"])


if __name__ == "__main__":
    main()

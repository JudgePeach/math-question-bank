"""Reproduce the pre-migration build in a fresh, private, source-only directory."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from mathbank.paths import PROJECT_ROOT, SYSTEM_GENERATED_DIR

REVISION = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
LAB = SYSTEM_GENERATED_DIR / "native-validation"
DOMAINS = {
    "P2": r"question_(duplicate|fingerprint)|math_key_equivalence",
    "P3": r"agent_|database|question_(order|quer|search|sort)|search_questions|large_library",
    "P6": r"asset_|image_lifecycle|question_asset|library_transfer|full_backup|tiered_|sync|content_source|source_comment|raster_validation|background_export",
    "P7": r"ai_|single_ocr|ocr_|multimodal|siliconflow|task_manager|tikz_|classification|knowledge_(annotation|classification|complex|image|prompt|solution)",
    "P9": r"paper|custom_paper|saved_paper|latex|export_|inline_tikz|.*_export|pdf_(cjk|compile|fullwidth)|word_(answer|examzh|image_size)|markdown_table",
    "P8.2": r"docx|word_|omml|mtef",
    "P8.3": r"pdf_(native|inspector|raster|hybrid|layout|composite|inline|image|multicolumn|parallel_native|symbol)",
    "P8.4": r"pdf_|source_|document_project|document_task|document_runtime|transient_document|zxxk",
    "P8.1": r"import|tex_import|markdown|document_import|content_lock",
    "P10": r"release_|windows_|launcher_|gitignore|runtime_components",
    "P1": r"architecture|storage_access|server_config|health|processing_|main_processing",
    "P5": r"api$|association|curriculum|knowledge_|sub_knowledge|question_|image_|ui_settings|startup_knowledge|fillin_normalizer",
    "P4": r"bank_|choice|currency|editor|equation|examzh|fillin|formula|fraction|frontend|math_|parallelogram|preview|qa_workspace|school_math|sidebar",
}


def classify(name):
    stem = Path(name).stem.removeprefix("test_")
    return next(stage for stage, pattern in DOMAINS.items() if re.match(pattern, stem))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def checkout(destination):
    archive = subprocess.check_output(
        ["git", "archive", "--format=zip", REVISION],
        cwd=PROJECT_ROOT,
    )
    manifest = {}
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        for file in z.infolist():
            name = file.filename
            if file.is_dir() or name.startswith(("static/uploads/", "data_backup/")):
                continue
            if name != ".env.example" and Path(name).name.startswith(".env"):
                raise ValueError("unexpected environment file")
            manifest[name] = hashlib.sha256(z.read(file)).hexdigest()
            z.extract(file, destination)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=[10000, 50000, 100000])
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--slow-samples", type=int, default=5)
    parser.add_argument("--suite", action="store_true", help="Run the original pytest suite, too")
    parser.add_argument(
        "--queries-only", action="store_true", help="Omit the slow sharing/export round trip"
    )
    args = parser.parse_args()
    if not all(20 <= n <= 100000 for n in args.sizes) or min(args.samples, args.slow_samples) < 1:
        parser.error("expected 20..100000 questions and positive sample counts")
    LAB.mkdir(parents=True, exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="p0-", dir=LAB))
    print(run.name, flush=True)
    project = run / "source"
    manifest = checkout(project)
    coverage = {n: classify(n) for n in sorted(manifest) if re.fullmatch(r"tests/test_.*\.py", n)}
    if len(coverage) != 413:
        raise ValueError("frozen suite is incomplete")
    write_json(run / "source.json", dict(revision=REVISION, files=manifest))
    write_json(run / "coverage.json", coverage)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(
            ("MATHBANK_", "PYTHON", "OPENAI_", "ANTHROPIC_", "PDF_OCR_", "PYTEST_", "GIT_CONFIG_")
        )
    }
    python = [sys.executable, "-B", "-X", "utf8"]
    worker = Path(__file__).with_name("measure.py").resolve()
    for size in args.sizes:
        subprocess.run(
            [
                *python,
                "-I",
                str(worker),
                str(size),
                str(args.samples),
                str(0 if args.queries_only else args.slow_samples),
            ],
            cwd=project,
            env=env,
            check=True,
        )
    if args.suite:
        suite = run / "original"
        checkout(suite)
        subprocess.run(
            [*python, "-m", "pytest", "-q", "tests", "--tb=short", "--junitxml=../original.xml"],
            cwd=suite,
            env=env,
            check=True,
        )


if __name__ == "__main__":
    main()

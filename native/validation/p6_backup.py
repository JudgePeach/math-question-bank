"""Verify cross-version backups, with no path or credentials from an installed library."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from PIL import Image
from .baseline import LAB, PROJECT_ROOT
from .desktop import prepare
from .p5_writer import IMAGE, send

EXE = ".exe" if os.name == "nt" else ""
CLI = PROJECT_ROOT / "native/target/debug" / ("mathbank" + EXE)
WRITER = CLI.parent / "examples" / ("writer_probe" + EXE)
DB = "math_question_bank.db"
URL = "/static/uploads/" + IMAGE


def cli(*args, fail=False):
    result = subprocess.run([CLI, *args], capture_output=True, encoding="utf8", timeout=90)
    if fail:
        assert result.returncode != 0, args[0]
        return
    assert result.returncode == 0, (args[0], result.stderr[:180])
    return json.loads(result.stdout)


def snapshot(root):
    path = root / DB
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        tables = [r[0] for r in db.execute(
            "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        assert len(tables) == 13
        rows = {t: db.execute(f'SELECT * FROM "{t}" ORDER BY rowid').fetchall() for t in tables}
    return rows, (root / "data_backup/custom_metadata.json").read_bytes()


def seed(root):
    images = root / "static/uploads"
    images.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", (73, 91), "#233a91").save(images / IMAGE)
    Image.new("RGB", (8, 12)).save(images / "unreferenced.png")
    (root / ".env").write_text("DEEPSEEK_API_KEY=synthetic-test-only\n", encoding="utf8")
    with subprocess.Popen([WRITER, root], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          encoding="utf-8") as p:
        def post(path, data):
            response = send(p, dict(method="POST", path="/api/" + path, body=data))
            assert response["status"] == 200, (path, response["status"])
            return response["body"]

        metadata = send(p, dict(method="GET", path="/api/config/metadata"))["body"]
        post("config/metadata", metadata)
        question = dict(question_type="detailed_answer", difficulty="normal",
                        knowledge_points=[dict(code="1015", status="suggested", evidence={"page": 1})])
        post("questions", dict(question, content="求函数的值域 $f(x)=x^2$。",
                               answer_markdown="非负实数。", source="教材 | 例2.3"))
        post("questions", dict(question, content=f"见例2.3。![示意图]({URL})", image_paths=[URL],
                               related_question_id="1", source="教材 | 例2.4"))
        post("paper/save", dict(title="合成试卷", paper_type="exam_19",
                                questions=[dict(id=1, score=8), dict(id=2, score=9)]))
        p.stdin.close()
    assert p.returncode == 0


def python_reference(root, native, output, restored, missing=False):
    """Import the exact archived 3.1.1 modules, not the developer's installation."""
    program = """
import sys
from pathlib import Path
root = Path.cwd()
sys.path.insert(0, str(root))
from mathbank import backup
from mathbank.paths import PROJECT_ROOT
assert PROJECT_ROOT.resolve() == root
native, output, restored = map(Path, sys.argv[1:4])
partial = sys.argv[4]=='True'
manifest = backup.verify_full_backup(native)
assert manifest['format_version']==(3 if partial else 2)
if not partial:
    backup.restore_full_backup(native, database_path=restored/'math_question_bank.db',
        uploads_dir=restored/'static/uploads', metadata_path=restored/'data_backup/custom_metadata.json',
        safety_backup_dir=restored/'data_backup/pre_restore', runtime_lock_path=restored/'.system_generated/runtime.lock')
archive=backup.create_full_backup(output_dir=output,allow_missing_uploads=partial)
print(archive.name)
"""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MATHBANK_", "PYTHON"))
           and not k.upper().endswith(("_API_KEY", "_TOKEN", "_BASE_URL"))}
    proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", program,
                           native, output, restored, str(missing)], cwd=root, text=True, encoding="utf8",
                          capture_output=True, check=False, env=env, timeout=120)
    assert proc.returncode == 0, proc.stderr[-1200:]
    return output / proc.stdout.strip().splitlines()[-1]


def main():
    root, old_target = prepare(True), prepare(True)
    seed(root)
    seed(old_target)
    before = snapshot(root)
    assert before[0]["question_references"] and before[0]["paper_questions"]
    original_image = (root / URL[1:]).read_bytes()
    work = Path(tempfile.mkdtemp(prefix="p6-backup-", dir=LAB))
    archive = work / "完整备份.zip"
    report = cli("backup", root, archive)
    assert report["assets_complete"] and report["upload_file_count"] == 1
    cli("backup", root, archive, fail=True)
    reference = python_reference(root, archive, work, old_target)
    assert snapshot(old_target) == before
    assert (old_target / URL[1:]).read_bytes() == original_image
    assert not (old_target / "static/uploads/unreferenced.png").exists()
    assert cli("verify-backup", reference) == report
    cli("backup", root, root / "static/uploads/invalid.zip", fail=True)
    trial_name = subprocess.check_output(
        [sys.executable, "-B", "-m", "native.validation.desktop", "--restore", reference, "--prepare-only"],
        cwd=PROJECT_ROOT, encoding="utf8").strip()
    recovered = LAB / trial_name
    assert (recovered / "main.py").is_file() and snapshot(recovered) == before
    assert (recovered / URL[1:]).read_bytes() == original_image
    with ZipFile(archive) as z, ZipFile(reference) as original:
        assert set(z.namelist()) == set(original.namelist())
        for name in ("content_sources.json", "CONTENT_SOURCES.txt", "uploads/" + IMAGE):
            assert z.read(name) == original.read(name), name
        assert all(not name.endswith((".env", "unreferenced.png")) for name in z.namelist())
        members = {name: z.read(name) for name in z.namelist()}

    def edit_archive(name, edits):
        files = dict(members)
        manifest = json.loads(files["manifest.json"])
        edits(manifest, files)
        files["manifest.json"] = json.dumps(manifest, ensure_ascii=False).encode("utf8")
        with ZipFile(work / name, "w", compression=ZIP_DEFLATED) as z:
            for member, data in files.items():
                z.writestr(member, data)
        return work / name

    def bad_notice(manifest, files):
        key = "CONTENT_SOURCES.txt"
        files[key] = b"  "
        manifest["files"][key].update(size=2, sha256=hashlib.sha256(files[key]).hexdigest())

    def legacy(manifest, files):
        manifest["format_version"] = 1
        manifest["database"].pop("referenced_uploads")
        manifest["database"].pop("structured_upload_references")
        files["uploads/.gitkeep"] = b""
        manifest["files"]["uploads/.gitkeep"] = {"size": 0, "sha256": hashlib.sha256(b"").hexdigest()}
        manifest["upload_file_count"] += 1

    for package in (reference, archive, edit_archive("legacy.zip", legacy)):
        report = cli("restore-copy", work, package)
        candidate = work / ".system_generated/native-validation" / report["lab"]
        assert snapshot(candidate) == before
        assert (candidate / URL[1:]).read_bytes() == original_image
        assert not (candidate / ".env").exists()
    print("v1 fixture and v2 bidirectional restore passed, including 13 tables, bytes and source notices")

    for name, change in (
        ("changed", lambda m, f: f.update({"uploads/" + IMAGE: b"corrupt"})),
        ("count", lambda m, f: m["database"]["row_counts"].update(questions=999)),
        ("extra", lambda m, f: f.update({"uploads/extra.png": b"unexpected"})),
        ("inconsistent", lambda m, f: m["database"].update(referenced_uploads=[])),
        ("missing", lambda m, f: f.pop("uploads/" + IMAGE)),
        ("blank-notice-with-correct-hash", bad_notice),
    ):
        damaged = edit_archive(name + ".zip", change)
        cli("verify-backup", damaged, fail=True)
        parent = work / ".system_generated/native-validation"
        previous = set(parent.iterdir())
        cli("restore-copy", work, damaged, fail=True)
        assert set(parent.iterdir()) == previous
    print("damaged archives rejected without publishing a partial library")

    # This path belongs solely to the fresh synthetic source created above.
    (root / URL[1:]).rename(work / "reserved.png")
    partial = work / "partial.zip"
    cli("backup", root, partial, fail=True)
    assert not partial.exists()
    report = cli("backup", root, partial, "--allow-missing")
    assert not report["assets_complete"] and report["missing_upload_count"] == 1
    py_partial = python_reference(root, partial, work, old_target, missing=True)
    assert cli("verify-backup", py_partial) == report
    restored = cli("restore-copy", work, py_partial)
    candidate = work / ".system_generated/native-validation" / restored["lab"]
    assert snapshot(candidate) == before and not (candidate / URL[1:]).exists()
    assert snapshot(root) == before
    print("v3 explicit missing image declaration passed in both directions")


if __name__ == "__main__":
    main()

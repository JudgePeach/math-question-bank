"""Offline comparison with the frozen library-transfer and derived files."""
import hashlib
import json
import re
import sqlite3
from contextlib import closing
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from .p6_backup import LAB, DB, IMAGE, URL, seed, cli, snapshot, prepare


def original(root, operation, path):
    source = """
import sys
from pathlib import Path
root=Path.cwd()
sys.path.insert(0,str(root))
from mathbank.database import SessionLocal
from mathbank.paths import PROJECT_ROOT
from mathbank import library_transfer as transfer
from mathbank import sync_helper
assert PROJECT_ROOT.resolve() == root
action, path = sys.argv[1], Path(sys.argv[2])
with SessionLocal() as db:
    if action=="export":
        transfer.export_library_zip(db, path, uploads_dir=root/"static/uploads")
        db.rollback()
        sync_helper.export_database_to_files(db,quiet=True)
    elif action=="inspect":
        transfer.inspect_library_zip(path)
    else:
        transfer.import_library_zip(db, path, uploads_dir=root/"static/uploads")
"""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("MATHBANK_", "PYTHON"))
           and not k.upper().endswith(("_API_KEY", "_TOKEN", "_BASE_URL"))}
    proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", source,
                           operation, path], cwd=root, encoding="utf8", capture_output=True, env=env, timeout=90)
    assert proc.returncode == 0, proc.stderr[-1200:]


def fixture():
    root = prepare(True)
    seed(root)
    work = Path(tempfile.mkdtemp(prefix="p6-share-", dir=LAB))
    path = work / "original.zip"
    original(root, "export", path)
    return root, work


def package(path):
    with ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist()}


def changed(original, destination, rewrite):
    files = package(original)
    records = json.loads(files["questions.json"])
    manifest = json.loads(files["manifest.json"])
    rewrite(records, files, manifest)
    if records:
        files["questions.json"] = json.dumps(records, ensure_ascii=False).encode()
    for entry in manifest["files"]:
        raw = files[entry["name"]]
        entry.update(sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))
    files["manifest.json"] = json.dumps(manifest).encode()
    with ZipFile(destination, "x", ZIP_DEFLATED) as z:
        for key, raw in files.items():
            z.writestr(key, raw)


def bad_archives(root, work):
    def duplicate_key(q, files, manifest):
        q.clear()
        files["questions.json"] = files["questions.json"].replace(b'"id":1', b'"id":1,"id":1', 1)
    cases = [
        lambda q, f, m: q[1].update(id=1),
        lambda q, f, m: q[1].update(unknown_key=True),
        lambda q, f, m: q[1]["knowledge_points"][0].update(name="冲突"),
        lambda q, f, m: q[1]["question_references"][0].update(start=-1),
        lambda q, f, m: q[1].update(image_paths=["/static/uploads/../outside.png"]),
        lambda q, f, m: q[1].update(active_version_code="B"),
        lambda q, f, m: f.update({"assets/000001.png": b"invalid raster"}),
        lambda q, f, m: f.update({"../outside": b"extra"}),
        lambda q, f, m: m.update(content_sources_included=False),
        duplicate_key,
    ]
    before = snapshot(root)
    for i, modify in enumerate(cases):
        path = work / f"bad-{i}.zip"
        changed(work / "original.zip", path, modify)
        cli("share-inspect", path, fail=True)
        cli("share-import", root, path, fail=True)
    assert snapshot(root) == before
    assert not list((root / "static/uploads").glob("shared_*"))
    return len(cases)


def check_rows(root, expected):
    rows = snapshot(root)[0]
    old, other, first, second = rows["questions"]
    assert old[0] == 1 and other[0] == 2 and first[0] == 3 and second[0] == 4
    assert old[2:11] == first[2:11] and old[11] == other[11] != first[11] == second[11]
    assert first[-2] == second[-2] == 0
    assert len(rows["papers"]) == 1 and len(rows["paper_questions"]) == 2
    assert (root / URL[1:]).read_bytes() == expected
    path, = json.loads(second[12])
    assert path != URL and (root / path[1:]).read_bytes() == expected and path in second[2]
    ref = rows["question_references"][-1]
    assert ref[1:4] == (4, 3, "content") and ref[-2] == "resolved"
    assert ref[9] == hashlib.sha256(second[2].encode()).hexdigest()
    assert json.loads(rows["question_knowledge_points"][-1][8]) == {"page": 1}
    assert len(rows["library_import_receipts"]) == 1
    assert len(rows["question_fingerprints"]) == 4
    return rows


def shifted(q, files, manifest):
    old = q[1]
    literal = f"`![字面量]({URL})`"
    s = f"🟩![图]({URL})见例2.3。{literal}"
    start = s.index("例2.3")
    old["content"] = s
    old["image_layouts"] = {IMAGE: {"align": "left", "size": "small"}}
    old["question_references"][0].update(
        start=start, end=start+4, prefix=s[start-24:start], suffix=s[start+4:start+28],
        field_sha256=hashlib.sha256(s.encode()).hexdigest())
    old["answer_markdown"] = f"![配图]({URL})"
    old["knowledge_points"][0].update(evidence_source="answer_markdown", evidence=old["answer_markdown"])
    old["curriculum_mappings"][0].update(
        compulsory=None, sub_knowledge=[dict(compulsory="选修", chapter="立体几何", knowledge="平面")])
    q.reverse()


def rollback(root, path):
    before = snapshot(root)
    uploads = root / "static/uploads"
    names = sorted(uploads.iterdir())
    with closing(sqlite3.connect(root / DB)) as db:
        db.execute("CREATE TRIGGER reject_share BEFORE INSERT ON library_import_receipts "
                   "BEGIN SELECT RAISE(ABORT,'test'); END")
    try:
        cli("share-import", root, path, fail=True)
        assert snapshot(root) == before and sorted(uploads.iterdir()) == names
    finally:
        with closing(sqlite3.connect(root / DB)) as db:
            db.execute("DROP TRIGGER reject_share")


def main():
    root, work = fixture()
    frozen, native = work / "original.zip", work / "native.zip"
    assert cli("share-inspect", frozen)["question_count"] == 2
    assert cli("share-export", root, native)["image_count"] == 1
    cli("share-export", root, native, fail=True)
    a, b = package(frozen), package(native)
    assert json.loads(a["questions.json"]) == json.loads(b["questions.json"])
    for name in ["content_sources.json", "CONTENT_SOURCES.txt", "assets/000001.png"]:
        assert a[name] == b[name]
    original(root, "inspect", native)
    def derived():
        directory = root / "data_backup"
        def read(name):
            return (directory / name).read_text(encoding="utf8")
        md = re.sub(r"最新同步时间.*", "", read("questions_library.md"))
        assert "非负实数" not in md
        return json.loads(read("questions_backup.json")), md, read("content_sources.json"), read("CONTENT_SOURCES.txt")
    previous = derived()
    assert cli("derive", root)["question_count"] == 2
    actual = derived()
    assert actual == previous, [i for i in range(4) if actual[i] != previous[i]]
    rejected = bad_archives(root, work)
    rollback(root, frozen)
    py = prepare(True)
    seed(py)
    original(py, "import", native)
    output = cli("share-import", root, frozen)
    assert output["id_map"] == {"1": 3, "2": 4}
    assert cli("verify-backup", root / "data_backup/pre_restore" / output["backup"])
    py_rows = check_rows(py, a["assets/000001.png"])
    native_rows = check_rows(root, a["assets/000001.png"])
    for key in ["question_curriculums", "question_source_labels", "question_sub_knowledge"]:
        assert py_rows[key] == native_rows[key]
    for left, right in zip(py_rows["question_fingerprints"][-2:], native_rows["question_fingerprints"][-2:]):
        assert left[:-1] == right[:-1], [i for i, (l, r) in enumerate(zip(left, right)) if l != r]
    before = snapshot(root)
    cli("share-import", root, frozen, fail=True)
    cli("share-import", root, frozen, "--confirm-repeat", "0"*64, fail=True)
    assert before == snapshot(root)
    assert cli("share-import", root, frozen, "--confirm-repeat", output["archive_sha256"])["imported_count"] == 2
    assert len(list((root / "static/uploads").glob("shared_*"))) == 2
    partial = work / "partial.zip"
    assert cli("share-export", root, partial, "2")["question_count"] == 1
    cli("share-import", root, partial)
    assert snapshot(root)[0]["question_references"][-1][-2:] == ("unresolved", "target_outside_share")
    variant = work / "shifted.zip"
    changed(frozen, variant, shifted)
    ids = cli("share-import", root, variant)["id_map"]
    rows = snapshot(root)[0]
    q, ref = rows["questions"][-2], rows["question_references"][-1]
    assert q[0] == ids["2"] and q[4] is None and ref[2] == ids["1"]
    assert q[2][ref[4]:ref[5]] == "例2.3" and f"`![字面量]({URL})`" in q[2]
    assert ref[9] == hashlib.sha256(q[2].encode()).hexdigest()
    assert json.loads(rows["question_knowledge_points"][-2][8]) == q[9]
    assert rows["question_sub_knowledge"][-1][2:5] == ("选修", "立体几何", "平面")
    assert Path(json.loads(q[12])[0]).name in json.loads(q[20])
    print(json.dumps(dict(share_v1="both directions", invalid=rejected, rollback=True,
                          repeat="explicit", outside_target="unresolved", unicode_offsets=True)))


if __name__ == "__main__":
    main()

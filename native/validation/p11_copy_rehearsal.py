"""P11 preparation only: prove copy, rollback, and archive boundaries on fresh fixtures.

The only external input is the native CLI executable. There is deliberately no
option for a library, document, volume, backup, credential, or restore target.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import closing, contextmanager
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[2]
FROZEN = "7522ac3aa20f3cfe58eec81697a5934f3568fe8a"
DB = "math_question_bank.db"
MARKER = ".p11-rehearsal-synthetic"
IMAGE = "fixture-diagram.png"
METADATA = "data_backup/custom_metadata.json"
DOC = ".system_generated/document_projects/fixture/source.bin"
DOCUMENT_MANIFEST = ".system_generated/document_projects/fixture/draft.json"
TASK = ".system_generated/document_tasks/fixture.source"
INDEX = ".system_generated/tiered_storage/catalog.sqlite"
EXTERNAL = ".system_generated/tiered_storage/config.json"
LOCAL_OPTIONS = "local-rehearsal-options.json"
NON_SECRET_CANARY = b"P11_REHEARSAL_SYNTHETIC_CANARY=not_a_credential\n"


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def digest(value):
    return sha256(value).hexdigest()


def file_hash(path):
    with path.open("rb") as handle:
        hashed = sha256()
        for block in iter(lambda: handle.read(1 << 20), b""):
            hashed.update(block)
    return hashed.hexdigest()


def no_link(path):
    info = path.lstat()
    check(not stat.S_ISLNK(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    ), "fixture or output must not be a link/reparse point")
    return info


def checked_dir(path, parent):
    check(path.is_absolute() and path.is_relative_to(parent) and path != parent,
          "expected a new directory below the fixture root")
    check(path.resolve(strict=True) == path and stat.S_ISDIR(no_link(path).st_mode),
          "fixture directory cannot be redirected")
    return path


def lab_root():
    state = ROOT / ".system_generated"
    state.mkdir(exist_ok=True)
    checked_dir(state, ROOT)
    lab = state / "native-validation"
    lab.mkdir(exist_ok=True)
    return checked_dir(lab, state)


def safe_put(root, relative, data):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    check(path.parent.resolve(strict=True) == path.parent and path.is_relative_to(root),
          "fixture path escaped its root")
    with path.open("xb") as handle:
        handle.write(data)


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, sort_keys=True) + "\n").encode()


def snapshot(path):
    # The harness holds no writer and requires checked database copies to have
    # no WAL frames; a prior read-only SQLite verify can leave an empty sidecar.
    # Immutable mode also avoids adding sidecars to the source.
    wal = Path(str(path) + "-wal")
    check(not wal.exists() or (stat.S_ISREG(no_link(wal).st_mode) and wal.stat().st_size == 0),
          "unexpected nonempty SQLite WAL; refusing immutable comparison")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        check(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite integrity failed")
        check(not db.execute("PRAGMA foreign_key_check").fetchall(), "foreign-key check failed")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        names = [r[0] for r in db.execute(
            "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        check(version == 16 and len(names) == 13, "expected exactly the frozen 13-table schema 16")
        def rows(query):
            return db.execute(query).fetchall()
        tables = {n: rows('SELECT * FROM "' + n.replace('"', '""') + '" ORDER BY rowid') for n in names}
        question_content = rows("SELECT id,content,answer_markdown,review,source FROM questions ORDER BY id")
        relations = rows("SELECT source_question_id,target_question_id,field,label_key,resolution_state "
                         "FROM question_references ORDER BY id")
        check(len(question_content) == 2 and [(r[0], r[1]) for r in relations] == [(2, 1)],
              "fixture must contain two questions and a resolved cross-reference")
        check(relations[0][4] == "resolved" and len(tables["paper_questions"]) == 2,
              "cross-reference or paper membership is missing")
        return {
            "tables": {name: {"rows": len(rows), "sha256": digest(json_bytes(rows))}
                       for name, rows in tables.items()},
            "question_payloads_sha256": digest(json_bytes(question_content)),
            "references_sha256": digest(json_bytes(relations)),
        }


def source_files(root):
    """Read only harness-created files; skip tool output directories explicitly."""
    result = {}
    for base, dirs, names in os.walk(root, followlinks=False):
        base = Path(base)
        for name in dirs[:]:
            no_link(base / name)
            if base == root / ".system_generated" and name.startswith("migration-"):
                dirs.remove(name)
        for name in names:
            path = base / name
            info = no_link(path)
            if path == root / ".system_generated/runtime.lock":
                continue
            check(stat.S_ISREG(info.st_mode), "special file in synthetic source")
            result[path.relative_to(root).as_posix()] = file_hash(path)
    return result


FROZEN_DRIVER = r"""
import json, sqlite3, sys
from pathlib import Path
root = Path.cwd()
sys.path.insert(0, str(root))
from mathbank.paths import PROJECT_ROOT, sqlite_url
assert PROJECT_ROOT.resolve() == root
args = sys.argv[1:]
mode, directory, token = args[:3]
source = Path(directory).resolve()
assert source.is_relative_to(root.parent) and source != root
assert (source / '.p11-rehearsal-synthetic').read_text(encoding='ascii') == token
if mode == 'hold':
    from mathbank.backup import acquire_runtime_lock
    ready = Path(args[3]).resolve()
    assert ready.parent == root.parent and not ready.exists()
    with acquire_runtime_lock(source / '.system_generated/runtime.lock'):
        with ready.open('xb') as marker:
            marker.write(b'locked')
        assert sys.stdin.readline().strip() == 'release'
elif mode == 'verify_zip':
    from mathbank.backup import verify_full_backup
    archive = Path(args[3]).resolve()
    assert archive.is_relative_to(root.parent)
    result = verify_full_backup(archive)
    print(json.dumps({'version': result['format_version'], 'secrets': result.get('secrets_included')}))
else:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from mathbank.database import Base, Question, QuestionCurriculum, Paper, PaperQuestion
    from mathbank.db_migrations import migrate_database
    from mathbank.question_references import sync_question_references, sync_question_source_labels, reference_payloads
    dbpath = source / 'math_question_bank.db'
    if mode == 'seed':
        assert not dbpath.exists()
        engine = create_engine(sqlite_url(dbpath))
        Base.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.exec_driver_sql('PRAGMA user_version=16')
        assert migrate_database(engine)['backup'] is None
        with Session(engine) as db, db.begin():
            original = Question(id=1, question_type='detailed_answer', difficulty='normal',
                content=r'求函数值域 $f(x)=x^2$。', answer_markdown='非负实数。', source='合成教材 | 例2.3',
                association_group_id='rehearsal-variants', display_order=1)
            related = Question(id=2, question_type='detailed_answer', difficulty='normal',
                content=r'见例2.3。![示意图](/static/uploads/fixture-diagram.png) 求 $\frac{1}{2}$。',
                answer_markdown=r'保留 $\frac{1}{2}$ 和标点。',
                review='仅合成预演。', source='合成教材 | 例2.4',
                association_group_id='rehearsal-variants', display_order=2)
            related.image_paths = ['/static/uploads/fixture-diagram.png']
            db.add_all([original, related]); db.flush()
            for q in [original, related]:
                db.add(QuestionCurriculum(question_id=q.id, version_code='A',
                    compulsory='必修一', chapter='函数', knowledge='值域'))
                sync_question_source_labels(db, q)
            for q in [original, related]:
                sync_question_references(db, q)
            paper = Paper(id=1,title='合成试卷',paper_type='exam',total_score=17,metadata_json='{"show_notice":false}')
            db.add(paper); db.flush()
            db.add_all([PaperQuestion(paper_id=1,question_id=1,order_index=0,score=8),
                        PaperQuestion(paper_id=1,question_id=2,order_index=1,score=9)])
        engine.dispose()
    else:
        wal = Path(str(dbpath)+'-wal')
        assert mode == 'reopen' and dbpath.is_file() and (not wal.exists() or wal.stat().st_size == 0)
        engine = create_engine('sqlite://', creator=lambda: sqlite3.connect(
            dbpath.as_uri()+'?mode=ro&immutable=1', uri=True))
        assert migrate_database(engine)['backup'] is None
        with Session(engine) as db:
            qs = db.query(Question).order_by(Question.id).all()
            relations = reference_payloads(db, qs)
            result = {'questions': [(q.id,q.content,q.answer_markdown,q.source) for q in qs],
                      'image_paths': qs[1].image_paths,
                      'paper': db.get(Paper,1).total_score, 'relations': relations}
            print(json.dumps(result,sort_keys=True,ensure_ascii=False))
        engine.dispose()
"""


class Rehearsal:
    def __init__(self, binary, work):
        self.binary = binary
        self.work = work
        self.token = uuid.uuid4().hex
        self.frozen = work / "frozen"
        self.frozen.mkdir()
        self.source = self.fixture("original")
        home = work / "synthetic-home"
        home.mkdir()
        # No user config locations or provider variables are inherited.
        self.env = {k: v for k, v in os.environ.items()
                    if k.upper() in {"SYSTEMROOT", "WINDIR", "COMSPEC", "SYSTEMDRIVE",
                                     "LANG", "LC_ALL", "LC_CTYPE"}}
        system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        self.env.update({
            "PATH": os.pathsep.join(map(str, [system / "System32", system])) if os.name == "nt" else "/usr/bin:/bin",
            **dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR"), str(home)),
        })
        git_env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        archive = subprocess.check_output(
            ["git", "archive", "--format=zip", FROZEN, "--", "mathbank"], cwd=ROOT, env=git_env, timeout=30
        )
        with ZipFile(io.BytesIO(archive)) as zipped:
            for entry in zipped.infolist():
                if entry.is_dir():
                    continue
                name = Path(entry.filename)
                check(name.parts[0] == "mathbank" and ".." not in name.parts and not name.is_absolute()
                      and not name.name.startswith(".env") and not stat.S_ISLNK(entry.external_attr >> 16),
                      "unexpected file in frozen source archive")
                safe_put(self.frozen, name, zipped.read(entry))

    def fixture(self, name):
        root = self.work / name
        root.mkdir()
        checked_dir(root, self.work)
        safe_put(root, MARKER, self.token.encode("ascii"))
        return root

    def guard(self, root):
        checked_dir(root, self.work)
        check((root / MARKER).read_text(encoding="ascii") == self.token, "synthetic sentinel mismatched")

    def native(self, *args, fail=False):
        proc = subprocess.run([self.binary, *args], cwd=self.work, env=self.env,
                              capture_output=True, encoding="utf-8", timeout=45)
        check((proc.returncode != 0) == fail, f"unexpected native result for {args[0]}")
        return None if fail else json.loads(proc.stdout)

    def frozen_args(self, mode, root, *args):
        self.guard(root)
        return [sys.executable, "-I", "-B", "-X", "utf8", "-c", FROZEN_DRIVER, mode, root, self.token, *args]

    def python(self, mode, root, *args):
        proc = subprocess.run(self.frozen_args(mode, root, *args), cwd=self.frozen, env=self.env,
                              capture_output=True, encoding="utf8", timeout=45)
        check(proc.returncode == 0, f"frozen Python {mode} failed: {proc.stderr[-1200:]}")
        return json.loads(proc.stdout) if proc.stdout else None

    @contextmanager
    def hold_frozen_lock(self):
        ready = self.work / "old-runtime-ready"
        proc = subprocess.Popen(self.frozen_args("hold", self.source, ready), cwd=self.frozen, env=self.env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                encoding="utf-8")
        try:
            for _ in range(250):
                if ready.exists() and ready.read_bytes() == b"locked":
                    break
                check(proc.poll() is None, "frozen lock holder stopped before acquiring the lock")
                time.sleep(0.04)
            else:
                raise AssertionError("frozen runtime lock did not become ready")
            yield
        finally:
            try:
                _, err = proc.communicate(input="release\n", timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise
            check(proc.returncode == 0, f"frozen lock holder did not close: {err[-1000:]}")

    def separate_evidence(self, source):
        """An explicit fixture-only archive; never a general config copier."""
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (44, 29), "white")
        ImageDraw.Draw(img).line([(3, 24), (39, 24), (20, 4), (3, 24)], fill="navy", width=2)
        png = io.BytesIO()
        img.save(png, format="PNG")
        data = png.getvalue()
        hash_ = digest(data)
        safe_put(source, f"static/uploads/{IMAGE}", data)
        safe_put(source, "static/uploads/unreferenced.png", data)
        safe_put(source, METADATA, json_bytes({"curriculum_version": "A", "fixture": "synthetic"}))
        safe_put(source, DOC, b"%PDF-1.4\n% Synthetic document evidence only\n%%EOF\n")
        safe_put(source, DOCUMENT_MANIFEST, json_bytes({"synthetic": True, "revision": 4}))
        safe_put(source, TASK, b"synthetic task original")
        # No mount, disk UUID discovery, retention worker, credential read, or
        # external symlink: the object store is another directory in the fixture.
        safe_put(source, EXTERNAL, json_bytes({
            "enabled": True, "volume_uuid": "12345678-1234-4234-8234-123456789012",
            "directory": "synthetic-objects",
        }))
        with closing(sqlite3.connect(source / INDEX)) as db, db:
            db.executescript("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT);"
                             "INSERT INTO meta VALUES('schema','1');"
                             "CREATE TABLE entries(path TEXT PRIMARY KEY,parent TEXT,sha256 TEXT,size INTEGER,state TEXT);")
            db.execute("INSERT INTO entries VALUES(?,?,?,?,?)",
                       (f"static/uploads/{IMAGE}", "unmounted-fixture", hash_, len(data), "backed"))
        external_object = f"mock-external/objects/{hash_[:2]}/{hash_}"
        safe_put(source, external_object, data)
        safe_put(source, LOCAL_OPTIONS, json_bytes({"schema": 1, "theme": "synthetic", "outside_runtime": True}))
        safe_put(source, ".env", NON_SECRET_CANARY)
        selected = [DOC, DOCUMENT_MANIFEST, TASK, INDEX, EXTERNAL, LOCAL_OPTIONS, external_object]
        entries = {name: (source / name).read_bytes() for name in selected}
        manifest = {name: {"bytes": len(packet), "sha256": digest(packet)} for name, packet in entries.items()}
        archive = self.work / "separate-synthetic-evidence.zip"
        with ZipFile(archive, "x", compression=ZIP_DEFLATED) as output:
            for name, packet in entries.items():
                output.writestr(name, packet)
            output.writestr("fixture-manifest.json", json_bytes(manifest))
        with ZipFile(archive) as verify:
            check(set(verify.namelist()) == set(selected + ["fixture-manifest.json"])
                  and json.loads(verify.read("fixture-manifest.json")) == manifest
                  and all(digest(verify.read(name)) == manifest[name]["sha256"] for name in selected),
                  "separate fixture archive parity failed")
        return archive, selected, hash_

    def resolve_report_copy(self, parent, name, pattern):
        check(isinstance(name, str) and re.fullmatch(pattern, name), "unexpected copy destination returned by Rust")
        return checked_dir(parent / name, self.work)

    def run(self):
        source = self.source
        self.python("seed", source)
        extra, selected, image_hash = self.separate_evidence(source)
        original_content = snapshot(source / DB)
        original_files = source_files(source)
        self.native("verify-db", source)
        with self.hold_frozen_lock():
            self.native("migrate-copy", source, fail=True)
            check(not list((source / ".system_generated").glob("migration-*")),
                  "migration made a workspace while old runtime owned the lock")
        check(source_files(source) == original_files, "lock rejection changed the source")
        print("Frozen old runtime held the lock; native migration refused without touching the source.", flush=True)

        full = self.work / "full-synthetic.zip"
        report = self.native("backup", source, full)
        check(report == self.native("verify-backup", full) and report["assets_complete"]
              and report["upload_file_count"] == 1 and report["schema_version"] == 16
              and report["metadata_included"], "full backup verification did not prove all core files")
        old_verification = self.python("verify_zip", source, full)
        check(old_verification == {"version": 2, "secrets": False}, "frozen Python rejected the native backup")
        full_hash = file_hash(full)
        self.native("backup", source, full, fail=True)
        check(file_hash(full) == full_hash, "existing archive was overwritten")
        with ZipFile(full) as zipped:
            expected = {"manifest.json", f"database/{DB}", f"uploads/{IMAGE}", "metadata/custom_metadata.json",
                        "content_sources.json", "CONTENT_SOURCES.txt"}
            check(set(zipped.namelist()) == expected and digest(zipped.read(f"uploads/{IMAGE}")) == image_hash,
                  "unexpected full backup contents or changed image")
            check(all(NON_SECRET_CANARY not in zipped.read(member) for member in expected),
                  "canary is not permitted in the backup")
        print("Native and frozen Python verified the v2 ZIP; document, external and local-options evidence stayed separate.", flush=True)

        self.guard(source)
        copy = self.native("migrate-copy", source)
        db_copy = self.resolve_report_copy(source / ".system_generated", copy["workspace"], r"migration-[A-Za-z0-9_-]+")
        check(copy["from_version"] == copy["to_version"] == 16
              and self.native("verify-db", db_copy)["integrity"] == "ok"
              and snapshot(db_copy / DB) == original_content, "database copy diverged")
        schema_backup, = (db_copy / "data_backup/schema_snapshots").glob("*.db")
        check(snapshot(schema_backup) == original_content
              and file_hash(schema_backup) == copy["backup_sha256"]
              == schema_backup.with_suffix(".db.sha256").read_text(encoding="utf-8").split()[0],
              "pre-upgrade snapshot or receipt differs")
        check(not (db_copy / "static/uploads").exists(), "migrate-copy unexpectedly claimed library assets")

        container = self.fixture("restore-container")
        self.guard(container)
        restore = self.native("restore-copy", container, full)
        restored = self.resolve_report_copy(container / ".system_generated/native-validation", restore["lab"], r"p5-[a-f0-9]{8}")
        check(restored != db_copy and restored != source and self.native("verify-db", restored)["integrity"] == "ok",
              "working library did not open independently")
        check(snapshot(restored / DB) == original_content
              and file_hash(restored / f"static/uploads/{IMAGE}") == image_hash
              and file_hash(restored / METADATA) == original_files[METADATA],
              "restored rows, image or metadata differ")
        check(not any((restored / name).exists() for name in selected + [".env", "static/uploads/unreferenced.png"]),
              "non-backup material was attached automatically")
        for other in [db_copy, restored]:
            safe_put(other, MARKER, self.token.encode("ascii"))
        before_old = self.python("reopen", source)
        check(self.python("reopen", db_copy) == self.python("reopen", restored) == before_old,
              "frozen read-only ORM returned a different question, reference or paper")
        check(source_files(source) == original_files, "successful copies changed original files")
        print("All 13 tables, question content, references, image bytes and metadata match; frozen Python reopened each database read-only.", flush=True)

        tampered = self.work / "tampered.zip"
        with ZipFile(full) as base, ZipFile(tampered, "x", compression=ZIP_DEFLATED) as output:
            for name in base.namelist():
                payload = base.read(name)
                if name == f"uploads/{IMAGE}":
                    payload = bytes([payload[0] ^ 1]) + payload[1:]
                output.writestr(name, payload)
        published = set(restored.parent.iterdir())
        self.native("verify-backup", tampered, fail=True)
        self.native("restore-copy", container, tampered, fail=True)
        check(set(restored.parent.iterdir()) == published, "a damaged archive published a partial library")

        missing = self.fixture("missing-image")
        shutil.copyfile(source / DB, missing / DB)
        (missing / "static/uploads").mkdir(parents=True)
        missing_zip = self.work / "would-omit-image.zip"
        self.native("backup", missing, missing_zip, fail=True)
        check(not missing_zip.exists(), "incomplete default backup was published")

        broken = self.fixture("bad-foreign-key")
        shutil.copyfile(source / DB, broken / DB)
        with closing(sqlite3.connect(broken / DB)) as db, db:
            db.execute("UPDATE question_references SET target_question_id=9999")
        broken_hash = file_hash(broken / DB)
        self.native("migrate-copy", broken, fail=True)
        check(file_hash(broken / DB) == broken_hash
              and not list(broken.glob(".system_generated/migration-*/" + DB)),
              "failed database migration modified its source or published")
        with closing(sqlite3.connect(restored / DB)) as db, db:
            db.execute("UPDATE questions SET content='copy-only edit' WHERE id=2")
        check(self.python("reopen", source) == before_old and source_files(source) == original_files,
              "rollback to untouched old library did not preserve content or bytes")
        print("Tampered ZIP, missing image and invalid FK all failed closed; draft edit in a copy had no effect on the old library.", flush=True)
        return {
            "kind": "synthetic-only-p11-copy-rehearsal",
            "frozen_python_commit": FROZEN,
            "native_cli_sha256": file_hash(self.binary),
            "schema_version": 16,
            "checks": {
                "frozen_python_lock_rejected_native_migration": True,
                "native_full_backup_verified_by_both_engines": True,
                "pre_upgrade_snapshot_verified": True,
                "original_files_unchanged_except_lock_and_intended_staging": True,
                "old_python_read_only_reopen": True,
                "restored_copy_verified": True,
                "negative_cases": ["lock held", "archive collision", "tampered ZIP", "missing image", "invalid FK"],
            },
            "archives": {"full_sha256": full_hash, "separate_synthetic_evidence_sha256": file_hash(extra),
                         "separate_file_count": len(selected)},
            "library": original_content,
            "image_sha256": image_hash,
            "formal_cutover": False,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True, help="locally built native mathbank CLI")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    check(binary.is_file(), "native CLI executable not found")
    lab = lab_root()
    with tempfile.TemporaryDirectory(prefix="p11-copy-rehearsal-", dir=lab) as raw:
        work = checked_dir(Path(raw), lab)
        result = Rehearsal(binary, work).run()
        name = work.name + ".json"
    safe_put(lab, name, json_bytes(result))
    print(name)


if __name__ == "__main__":
    main()

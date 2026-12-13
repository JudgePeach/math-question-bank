"""Cross-check offline migration against the public ORM and old SQL fixtures."""
from contextlib import closing
from pathlib import Path
import argparse
import platform
import runpy
import sqlite3
import subprocess
import tempfile

from sqlalchemy import create_engine
from mathbank import db_migrations
from mathbank.database import Base
from mathbank.paths import sqlite_url
from .p3_reader_parity import LAB, digest, family_hashes, invoke, require, write_json
from .schema import DDL, render


def seed(path, version, fixtures):
    if version in (5, 6, 7, 8):
        name = {5: "five", 6: "six", 7: "seven", 8: "eight"}[version]
        fixtures[f"_create_version_{name}_database"](path)
        return
    if version == 1:
        fixtures["_create_legacy_database"](path)
    elif version:
        engine = create_engine(sqlite_url(path))
        Base.metadata.create_all(engine)
        engine.dispose()
    with closing(sqlite3.connect(path)) as db, db:
        if version == 0:
            db.execute("CREATE TABLE questions(id INTEGER PRIMARY KEY,content TEXT NOT NULL)")
            db.execute("INSERT INTO questions VALUES(1,'历史题目')")
        if version <= 1:
            for column in ("question_type", "category_compulsory", "category_chapter",
                           "category_knowledge", "difficulty", "source", "answer_markdown",
                           "image_paths", "created_at"):
                db.execute(f"ALTER TABLE questions ADD COLUMN {column} TEXT DEFAULT ''")
        else:
            db.execute("INSERT INTO questions(id,content,image_paths) VALUES(1,'保留原文','[]')")
            for minimum, table in [(15, "library_import_receipts"), (14, "document_import_receipts"),
                                   (13, "question_references"), (13, "question_source_labels"),
                                   (12, "question_knowledge_points"), (12, "knowledge_point_curriculums"),
                                   (12, "knowledge_points"), (11, "question_sub_knowledge"),
                                   (6, "question_fingerprints")]:
                if version < minimum:
                    db.execute(f"DROP TABLE {table}")
            for minimum, col in [(10, "image_layouts"), (9, "figure_align_custom"), (9, "figure_size"),
                                 (5, "content_tikz_assets"), (4, "tikz_reference_image_path"), (3, "answer_tikz_assets")]:
                if version < minimum:
                    db.execute(f"ALTER TABLE questions DROP COLUMN {col}")
        db.execute(f"PRAGMA user_version={version}")


def check(binary, root, version, fixtures):
    root.mkdir()
    source = root / "math_question_bank.db"
    seed(source, version, fixtures)
    before = family_hashes(source)
    result = invoke(binary, "migrate-copy", root, [])
    require(before == family_hashes(source), "migration mutated source")
    work = root / ".system_generated" / result["workspace"]
    backup, = (work / "data_backup/schema_snapshots").glob("*.db")
    require(digest(backup) == result["backup_sha256"] == backup.with_suffix(".db.sha256").read_text().split()[0],
            "snapshot digest mismatch")
    dest = work / "math_question_bank.db"
    invoke(binary, "verify-db", work, [])
    with closing(sqlite3.connect(backup)) as original, closing(sqlite3.connect(dest)) as db:
        require(original.execute("PRAGMA user_version").fetchone()[0] == version, "snapshot too late")
        require(original.execute("PRAGMA journal_mode").fetchone()[0] == "delete", "snapshot needs WAL")
        require(db.execute("PRAGMA user_version").fetchone()[0] == 16, "wrong output version")
        for table in ["questions", "question_fingerprints", "papers", "paper_questions", "question_curriculums"]:
            columns = [f'"{r[1]}"' for r in original.execute(f"PRAGMA table_info({table})")]
            if not columns or (version < 2 and table != "questions"):
                continue
            sql = f"SELECT {','.join(columns)} FROM {table} ORDER BY 1"
            if table == "question_curriculums" and version < 16 and not original.execute(sql).fetchone():
                expected = original.execute("SELECT id,'A',category_compulsory,category_chapter,"
                                            "category_knowledge FROM questions ORDER BY id").fetchall()
                mappings = db.execute("SELECT question_id,version_code,compulsory,chapter,knowledge "
                                      "FROM question_curriculums ORDER BY question_id").fetchall()
                require(mappings == expected, "incorrect initial curriculum mappings")
                continue
            require(original.execute(sql).fetchall() == db.execute(sql).fetchall(), f"{table} values changed")
        if version == 1:
            require(db.execute("SELECT total_score FROM papers").fetchall() == [(10,)], "paper totals")
            require(db.execute("SELECT compulsory FROM question_curriculums").fetchall() == [("new",)], "mapping repair")
    engine = create_engine(sqlite_url(dest))
    try:
        require(db_migrations.migrate_database(engine)["backup"] is None, "Python rejected migrated database")
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    binary = parser.parse_args().binary.resolve(strict=True)
    require(render() == DDL.read_text(encoding="utf-8"), "DDL drift")
    fixtures = runpy.run_path(str(Path(__file__).resolve().parents[2] / "tests/test_database_migrations.py"))
    LAB.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="p3-migrations-", dir=LAB) as temp:
        for version in range(17):
            print(f"schema {version}", flush=True)
            check(binary, Path(temp) / str(version), version, fixtures)
        for i, sql in enumerate(("PRAGMA user_version=17", "DROP INDEX idx_question_fingerprints_band0",
                                 "UPDATE questions SET figure_size='broken'")):
            root = Path(temp) / f"invalid-{i}"
            root.mkdir()
            db = root / "math_question_bank.db"
            seed(db, 16, fixtures)
            with closing(sqlite3.connect(db)) as c, c:
                c.execute(sql)
            before = family_hashes(db)
            result = subprocess.run([binary, "migrate-copy", root], capture_output=True, timeout=30)
            require(result.returncode != 0 and before == family_hashes(db), "bad schema accepted or mutated")
            require(not list(root.glob(".system_generated/migration-*/math_question_bank.db")), "invalid copy published")
    name = f"p3-migrations-{platform.system()}-{platform.machine()}.json"
    write_json(LAB / name, {"versions": list(range(17)), "rejected": 3, "verified_by_python": True})
    print(name)


if __name__ == "__main__":
    main()

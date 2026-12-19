"""Compare release CLI wall time against the archived in-process P0 measurements."""
import argparse
import json
import shutil
import sqlite3
import statistics
import subprocess
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path
from zipfile import ZipFile

from .baseline import LAB, REVISION, PROJECT_ROOT
from .p6_backup import EXE, IMAGE, DB

CLI = PROJECT_ROOT / "native/target/release" / ("mathbank" + EXE)


@contextmanager
def empty():
    with tempfile.TemporaryDirectory(prefix="p5-", dir=LAB) as tmp:
        root = Path(tmp)
        (root / ".mathbank-lab").write_text(REVISION, encoding="ascii")
        yield root


def main():
    p = argparse.ArgumentParser()
    p.add_argument("run")
    args = p.parse_args()
    assert Path(args.run).name == args.run and args.run.startswith("p0-")
    baseline = LAB / args.run
    src = baseline / "10000"
    old = json.loads((src / "metrics.json").read_text(encoding="utf8"))
    timings = {"share_import_ms": [], "share_export_ms": [], "json_markdown_ms": []}

    def timed(key, *argv):
        start = time.perf_counter()
        result = subprocess.run([CLI, *argv], capture_output=True, encoding="utf8", timeout=240)
        assert not result.returncode, (key, result.stderr[:250])
        timings[key].append(round((time.perf_counter()-start)*1000, 3))
        return json.loads(result.stdout)

    with empty() as source:
        images = source / "static/uploads"
        images.mkdir(parents=True)
        shutil.copyfile(baseline / "source/static/uploads" / IMAGE, images / IMAGE)
        with closing(sqlite3.connect((src / "bank.db").as_uri()+"?mode=ro", uri=True)) as db:
            with closing(sqlite3.connect(source / DB)) as target:
                db.backup(target)
        for i in range(5):
            with empty() as dest:
                output = timed("share_import_ms", "share-import", dest, src / "share.zip")
                assert output["imported_count"] == 10000 and output["image_count"] == 1
                with closing(sqlite3.connect((dest / DB).as_uri()+"?mode=ro", uri=True)) as db:
                    for table in ("questions", "question_knowledge_points", "question_fingerprints"):
                        assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (10000,)
                    assert db.execute("SELECT count(*) FROM question_references").fetchone() == (10000//7,)
                    assert not db.execute("PRAGMA foreign_key_check").fetchall()
                image, = (dest / "static/uploads").glob("*.png")
                assert image.read_bytes() == (images / IMAGE).read_bytes()
            output = timed("share_export_ms", "share-export", source, source / f"native-{i}.zip")
            assert output["question_count"] == 10000
            assert timed("json_markdown_ms", "derive", source)["question_count"] == 10000
            print(i+1, {key: data[-1] for key, data in timings.items()}, flush=True)
        with ZipFile(src / "share.zip") as a, ZipFile(source / "native-0.zip") as b:
            expected = json.loads(a.read("questions.json"))
            actual = json.loads(b.read("questions.json"))
            assert actual == expected, next((i, [k for k in set(x)|set(y) if x.get(k)!=y.get(k)])
                                              for i, (x, y) in enumerate(zip(expected, actual)) if x != y)
            assert json.loads((source / "data_backup/questions_backup.json").read_text(encoding="utf8")) == expected
    for key, values in timings.items():
        median = statistics.median(values)
        print(key, "P50", median, "P95", max(values), "P0 ratio", round(old[key]["p50"]/median, 3))


if __name__ == "__main__":
    main()

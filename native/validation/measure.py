"""Private worker. Run through `python -m native.validation.baseline` only."""

from __future__ import annotations

import datetime as dt
import json
import math
import platform
import sys
import tempfile
import time
from pathlib import Path


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf-8")


def text(i):
    kind = ["函数", "导数", "数列", "向量", "概率"][i % 5]
    content = f"{kind}专题 {i}：已知 $f(x)=\\frac{{{i}x^2+1}}{{x+{1 + i % 37}}}$，求 $f(1)$。"
    if i % 7 == 0:
        content += f"参见例1.{i - 1}。"
    if i % 10 == 0:
        content += "\n![示意图](/static/uploads/0123456789abcdef0123456789abcdef.png)"
    return content


def seed(size, root):
    from PIL import Image, ImageDraw
    from sqlalchemy import create_engine

    from mathbank import database as db
    from mathbank.db_migrations import LATEST_SCHEMA_VERSION
    from mathbank.paths import UPLOADS_DIR, sqlite_url
    from mathbank.question_references import extract_references, extract_source_labels

    image = Image.new("RGB", (64, 64), "white")
    ImageDraw.Draw(image).line((3, 60, 32, 4, 60, 60, 3, 60), fill="black", width=2)
    UPLOADS_DIR.mkdir(exist_ok=True, parents=True)
    image.save(UPLOADS_DIR / "0123456789abcdef0123456789abcdef.png")
    engine = create_engine(sqlite_url(root / "bank.db"))
    db.configure_sqlite_wal(engine)
    db.Base.metadata.create_all(engine)
    start = dt.datetime(2025, 1, 1)
    with engine.begin() as conn:
        conn.exec_driver_sql(f"PRAGMA user_version={LATEST_SCHEMA_VERSION}")
        conn.execute(
            db.KnowledgePoint.__table__.insert(),
            dict(
                code="local:synth-01",
                name="代入求值",
                original_name="代入求值",
                source="local",
            ),
        )
        for first in range(1, size + 1, 1000):
            ids = range(first, min(first + 1000, size + 1))
            conn.execute(
                db.Question.__table__.insert(),
                [
                    dict(
                        id=i,
                        display_order=i,
                        content=text(i),
                        question_type="detailed_answer",
                        answer_markdown=rf"$\frac{{{i + 1}}}{{{2 + i % 37}}}$",
                        image_paths='["/static/uploads/0123456789abcdef0123456789abcdef.png"]'
                        if i % 10 == 0
                        else "[]",
                        created_at=start + dt.timedelta(seconds=i),
                        source=f"合成教材 | 例1.{i}",
                        category_compulsory="必修",
                        category_chapter="函数",
                        category_knowledge="求值",
                        association_group_id=f"group{i // 10}" if i % 10 in (1, 2) else "",
                    )
                    for i in ids
                ],
            )
            conn.execute(
                db.QuestionCurriculum.__table__.insert(),
                [
                    dict(
                        id=i,
                        question_id=i,
                        version_code="A",
                        compulsory="必修",
                        chapter="函数",
                        knowledge="求值",
                    )
                    for i in ids
                ],
            )
            conn.execute(
                db.QuestionKnowledgePoint.__table__.insert(),
                [
                    dict(
                        question_id=i,
                        point_code="local:synth-01",
                        status="suggested" if i % 3 else "confirmed",
                        evidence=json.dumps({"question": i}),
                    )
                    for i in ids
                ],
            )
            conn.execute(
                db.QuestionSourceLabel.__table__.insert(),
                [dict(question_id=i, **extract_source_labels(f"合成教材 | 例1.{i}")[0]) for i in ids],
            )
            refs = []
            for i in ids:
                if i % 7 == 0:
                    (reference,) = extract_references(text(i), "合成教材")
                    refs.append(
                        dict(
                            source_question_id=i,
                            target_question_id=i - 1,
                            field="content",
                            resolution_state="resolved",
                            **reference,
                        )
                    )
            if refs:
                conn.execute(db.QuestionReference.__table__.insert(), refs)
        conn.execute(
            db.Paper.__table__.insert(),
            [
                dict(id=i, title=f"合成试卷 {i}", created_at=start, total_score=100)
                for i in range(1, size // 20 + 1)
            ],
        )
        conn.execute(
            db.PaperQuestion.__table__.insert(),
            [
                dict(paper_id=i // 20 + 1, question_id=i + 1, order_index=i % 20)
                for i in range(size // 20 * 20)
            ],
        )
        require(not conn.exec_driver_sql("PRAGMA foreign_key_check").first(), "dangling reference")
        require(conn.exec_driver_sql("PRAGMA integrity_check").scalar() == "ok", "damaged fixture")
    return engine


def stats(values):
    ordered = sorted(values)
    return dict(
        n=len(values),
        p50=ordered[math.ceil(0.50 * len(values)) - 1],
        p95=ordered[math.ceil(0.95 * len(values)) - 1],
        raw=values,
    )


def measure(count, operation):
    times = []
    for _ in range(count):
        start = time.perf_counter_ns()
        result = operation()
        times.append(round((time.perf_counter_ns() - start) / 1e6, 4))
    return stats(times), result


def contracts(run, engine, count, metrics):
    import re
    from dataclasses import asdict

    import main
    from mathbank import __version__
    from mathbank.paths import ENV_EXAMPLE_FILE
    from mathbank.processing_limits import LIMIT_SPECS
    from mathbank.question_duplicates import (
        FINGERPRINT_VERSION,
        QuestionDuplicateInput,
        build_question_fingerprint,
        find_batch_duplicate_groups,
        rank_duplicate_candidates,
    )

    with engine.connect() as conn:
        ddl = conn.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type,name"
        )
        dump(
            run / "contract.json",
            dict(
                version=__version__,
                schema=conn.exec_driver_sql("PRAGMA user_version").scalar(),
                ddl=[row[0] for row in ddl],
                fingerprint=FINGERPRINT_VERSION,
                limits=LIMIT_SPECS,
                config=re.findall(
                    r"(?m)^[ \t#]*([A-Z][A-Z0-9_]*)\s*=", ENV_EXAMPLE_FILE.read_text("utf-8")
                ),
                routes=sorted(
                    f"{m} {r.path}" for r in main.app.routes for m in getattr(r, "methods", [])
                ),
            ),
        )
    dump(run / "openapi.json", main.app.openapi())
    examples = [text(i) for i in range(1, 46)] + [
        "求 $x^2+1=2$ 的实根。",
        "求 $x^{2}+1=2$ 的实根。",
        "求 $x^2-1=2$ 的实根。",
        r"选择 $\frac12$。\begin{choices}\item 1\item 2\item 3\item 4\end{choices}",
        "已知 $x>0$，求 $\\sqrt{x^2}$。",
        "已知 $x<0$，求 $\\sqrt{x^2}$。",
        text(1),
        text(10),
    ]
    inputs = [QuestionDuplicateInput(x, "略", "detailed_answer") for x in examples]
    metrics["fingerprints_ms"], fingerprints = measure(
        count, lambda: [build_question_fingerprint(x) for x in inputs]
    )
    metrics["batch_ms"], batch = measure(count, lambda: find_batch_duplicate_groups(fingerprints))
    dump(
        run / "duplicates.json",
        dict(
            inputs=[x.to_dict() for x in inputs],
            fingerprints=[x.to_dict() for x in fingerprints],
            rankings=[
                [asdict(x) for x in rank_duplicate_candidates(q, fingerprints)] for q in fingerprints
            ],
            batch=asdict(batch),
        ),
    )


def api_samples(run, engine, size, count, metrics):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import Session

    import main

    def session():
        with Session(engine) as db:
            yield db

    main.app.dependency_overrides[main.get_db] = session
    client = TestClient(main.app, raise_server_exceptions=True)
    try:

        def fetch(path):
            response = client.get(path)
            response.raise_for_status()
            return response.json()

        cases = {
            "list": "/api/questions?page=1&page_size=20",
            "search": "/api/questions?page=1&q=函数",
            "formula": "/api/questions?page=1&q=%5Cfrac",
            "number": "/api/questions?page=1&q=%237",
            "literal": "/api/questions?page=1&q=%25",
            "knowledge": "/api/questions?page=2&knowledge_point_codes=local:synth-01&knowledge_point_status=confirmed",
            "ascending": "/api/questions?page=2&page_size=13&sort=asc",
            "detail": "/api/questions/7",
        }
        results = {}
        for name, path in cases.items():
            elapsed, value = measure(1, lambda: fetch(path))
            metrics[f"first_api_{name}_ms"] = elapsed
            results[path] = value
            if name in {"list", "search", "detail"}:
                timings, other = measure(count, lambda: fetch(path))
                require(value == other, "unstable paged API response")
                metrics[f"api_{name}_ms"] = timings
        require(results[cases["list"]]["total"] == size, "wrong API population")
        require(results[cases["search"]]["total"] == size // 5, "wrong keyword population")
        dump(run / "api.json", results)
    finally:
        client.close()
        main.app.dependency_overrides.clear()
    with engine.connect() as conn:
        for name, condition in (("list", ""), ("search", "WHERE content LIKE '%函数%'")):
            sql = f"SELECT id,content FROM questions {condition} ORDER BY display_order DESC LIMIT 20"
            metrics[f"sql_{name}_ms"], _ = measure(count, lambda: conn.exec_driver_sql(sql).all())
    with Session(engine) as db:
        from mathbank.database import Question

        original = db.get(Question, 1).review

        def save():
            row = db.get(Question, 1)
            row.review = "" if row.review else "合成评析"
            db.commit()

        metrics["orm_save_ms"], _ = measure(count, save)
        db.get(Question, 1).review = original
        db.commit()


def exchange(run, engine, size, count, metrics):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from mathbank import database as db
    from mathbank import sync_helper
    from mathbank.library_transfer import export_library_zip, import_library_zip
    from mathbank.paths import UPLOADS_DIR, sqlite_url

    archive = run / "share.zip"

    def export():
        with Session(engine) as session:
            export_library_zip(session, archive, uploads_dir=UPLOADS_DIR)

    metrics["share_export_ms"], _ = measure(count, export)
    timings = []
    for _ in range(count):
        with tempfile.TemporaryDirectory(dir=run) as tmp:
            target = Path(tmp)
            imported = create_engine(sqlite_url(target / "destination.db"))
            try:
                db.configure_sqlite_wal(imported)
                db.Base.metadata.create_all(imported)
                with Session(imported) as session:
                    elapsed, _ = measure(
                        1, lambda: import_library_zip(session, archive, uploads_dir=target / "uploads")
                    )
                    timings.append(elapsed["p50"])
                    for model in (db.Question, db.QuestionFingerprint, db.QuestionKnowledgePoint):
                        require(
                            session.query(model).count() == size, f"wrong {model.__tablename__} count"
                        )
                    require(session.query(db.QuestionReference).count() == size // 7, "lost references")
                    require(len(list((target / "uploads").glob("*.png"))) == 1, "missing image")
            finally:
                imported.dispose()
    metrics["share_import_ms"] = stats(timings)

    def sync():
        with Session(engine) as session:
            sync_helper.export_database_to_files(session, quiet=True)

    metrics["json_markdown_ms"], _ = measure(count, sync)
    require(
        len(json.loads(Path(sync_helper.JSON_BACKUP_PATH).read_text("utf-8"))) == size, "bad export"
    )


def main():
    source = Path.cwd().resolve()
    run = source.parent
    require(
        sys.flags.isolated
        and source.name == "source"
        and run.name.startswith("p0-")
        and run.parent.name == "native-validation"
        and (run / "source.json").is_file()
        and not (source / ".env").exists(),
        "use the isolated baseline runner",
    )
    sys.path.insert(0, str(source))
    from mathbank.paths import PROJECT_ROOT

    require(PROJECT_ROOT == source, "wrong project")
    size, count, slow = map(int, sys.argv[1:])
    root = run / str(size)
    root.mkdir()
    metrics = {}
    dump(
        run / "host.json",
        dict(
            system=platform.system(), architecture=platform.machine(), python=platform.python_version()
        ),
    )
    print(f"seeding {size}", flush=True)
    engine = seed(size, root)
    try:
        contracts(run, engine, count, metrics)
        api_samples(root, engine, size, count, metrics)
        dump(root / "metrics.json", metrics)
        if size <= 10000 and slow:
            exchange(root, engine, size, slow, metrics)
    finally:
        engine.dispose()
    dump(root / "metrics.json", metrics)
    print(f"verified {size}", flush=True)


if __name__ == "__main__":
    main()

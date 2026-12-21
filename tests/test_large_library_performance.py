"""Large-bank read work and correctness on disposable, file-backed SQLite."""

import sqlite3

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from sqlalchemy.pool import QueuePool

from mathbank.agent_reads import AgentReader
from mathbank.curriculum_api import _library_stats
from mathbank.question_ordering import next_append_order
from scripts.search_questions import _search_page


@pytest.fixture
def library(tmp_path):
    path = tmp_path / "测试题库 #100%.db"
    with sqlite3.connect(path) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE questions (
                id INTEGER PRIMARY KEY, display_order INTEGER, content TEXT NOT NULL,
                created_at TEXT, difficulty TEXT, category_compulsory TEXT, category_chapter TEXT
            );
            CREATE INDEX position_idx ON questions (display_order);
            CREATE INDEX date_idx ON questions (created_at, id);
        """)
    db.close()
    return path


def test_mixed_first_page_and_append_use_bounded_index_work(library):
    with sqlite3.connect(library) as db:
        db.executemany("INSERT INTO questions (id,display_order,content) VALUES(?,?,'题目')",
                       ((n, n // 2 if n % 3 else None) for n in range(2, 30002)))
    db.close()
    with AgentReader(library) as reader:
        # Abort a full walk of the 30k index. Wall-clock limits depend on the host.
        reader.connection.set_progress_handler(lambda: 1, 20000)
        page = reader.search(page_size=3)
        assert [(q["id"], q["seq_num"]) for q in page["items"]] == [
            (30000, 30000), (29997, 29999), (29994, 29998),
        ]
        assert reader.get_questions(seq_nums=[30000, 29998], profile="candidate")["items"][-1]["id"] == 29994
        assert reader.search(page=10000, page_size=3)["items"][-1]["seq_num"] == 1
        assert len(reader._sequences) <= 6
    engine = create_engine(f"sqlite:///{library}")
    try:
        with engine.connect() as connection:
            connection.connection.dbapi_connection.set_progress_handler(lambda: 1, 20000)
            assert next_append_order(connection) == 30001
            connection.connection.dbapi_connection.set_progress_handler(None, 0)
            connection.exec_driver_sql("UPDATE questions SET display_order=40000 WHERE id=2")
            assert next_append_order(connection) == 40001
            connection.exec_driver_sql("UPDATE questions SET display_order=NULL")
            assert next_append_order(connection) is None
    finally:
        engine.dispose()


@pytest.mark.parametrize("mode", ["legacy", "dates", "custom", "mixed"])
def test_agent_order_and_rank_match_independent_sql(library, mode):
    with sqlite3.connect(library) as db:
        db.executemany(
            "INSERT INTO questions (id,display_order,content,created_at) VALUES(?,?,?,?)",
            ((i * 3, None if mode in ("legacy", "dates") or mode == "mixed" and i % 5 == 0
              else (i * 19) % 97 + 1, "函数" if i % 4 else "几何", f"2025-01-{i % 20 + 1:02}")
             for i in range(1, 356)),
        )
        if mode == "legacy":
            db.executescript("""
                CREATE TABLE old AS SELECT id,content,created_at FROM questions;
                DROP TABLE questions;
                ALTER TABLE old RENAME TO questions;
            """)
        key = "coalesce(display_order,id),id" if mode in ("custom", "mixed") else "id"
        order = [q[0] for q in db.execute("SELECT id FROM questions ORDER BY " + key)]
        dates = [q[0] for q in db.execute("SELECT id FROM questions ORDER BY created_at,id")]
    db.close()
    ranks = {qid: n for n, qid in enumerate(order, 1)}
    with AgentReader(library) as reader:
        for name in ("asc", "desc", "id_asc", "id_desc"):
            expected = sorted(order) if name.startswith("id_") else (dates if key == "id" else order)
            if name.endswith("desc"):
                expected = expected[::-1]
            for query in ("", "函数"):
                selected = [i for i in expected if not query or i // 3 % 4]
                for page in (1, 7, 18, 21, 2**63 - 1):
                    result = reader.search(query=query, sort=name, page_size=20, page=page)
                    assert result["total"] == len(selected)
                    assert [(item["id"], item["seq_num"]) for item in result["items"]] == [
                        (qid, ranks[qid]) for qid in selected[(page - 1) * 20:page * 20]
                    ]
        numbers = [350, 1, 177, 318, 16, 999]
        result = reader.get_questions(seq_nums=numbers, profile="candidate")
        assert result["missing_seq_nums"] == [999]
        assert [q["id"] for q in result["items"]] == [order[n - 1] for n in numbers[:-1]]


def test_large_cli_filters_once_and_hydrates_only_requested_batches(library):
    with sqlite3.connect(library) as db:
        db.executemany("INSERT INTO questions (id,display_order,content) VALUES(?,?,?)", (
            (i, i, "三角函数 100%_ " if i % 2 else "三角函数 100AA") for i in range(1, 1002)
        ))
    db.close()
    with AgentReader(library) as reader:
        statements = []
        reader.connection.set_trace_callback(statements.append)
        result = _search_page(reader, query="函数", limit=207, page=2, sort="asc", search_rules=[
            {"field": "content", "keyword": "函数 100%_", "operator": "include"},
        ])
        assert (result["total"], result["total_pages"], result["next_page"]) == (501, 3, 3)
        assert [item["seq_num"] for item in result["items"]] == list(range(415, 828, 2))
        assert sum(" LIKE " in sql for sql in statements) == 1
        full = [sql for sql in statements if "SELECT * FROM questions" in sql]
        assert len(full) == 3 and all(sql.count(",") < 100 for sql in full)
        last = _search_page(reader, limit=207, page=200, sort="asc")
        assert last["page"] == 5 and last["items"][0]["seq_num"] == 829
        assert last["next_page"] is None and last["truncated"] is True
        all_items = _search_page(reader, limit=-1, query="函数")
        assert len(all_items["items"]) == 1001 and not all_items["truncated"]


def test_stats_group_local_days_and_invalidate_per_connection(library):
    with sqlite3.connect(library) as db:
        db.executemany("INSERT INTO questions VALUES(?,NULL,'题',?,?,?,?)", [
            (1, "2026-12-31 15:59:59.999999", "normal", None, ""),
            (2, "2026-12-31 16:00:00.000000", "challenge", "", None),
            (3, None, "custom", "未分类", "未分章节"),
        ])
    db.close()
    engine = create_engine(f"sqlite:///{library}", poolclass=QueuePool, pool_size=1, max_overflow=0)
    statements = []
    event.listen(engine, "before_cursor_execute", lambda c, cur, sql, *args: statements.append(sql))
    try:
        with Session(engine) as session:
            stats = _library_stats(session)
            assert stats["total_count"] == 3 and stats["normal_count"] == stats["challenge_count"] == 1
            assert stats["daily_adds"] == {"2026-12-31": 1, "2027-01-01": 1}
            assert stats["compulsory_chapter_counts"] == {"未分类": {"未分章节": 3}}
            stats["compulsory_chapter_counts"]["未分类"].clear()
        statements.clear()
        with Session(engine) as session:
            assert _library_stats(session)["compulsory_chapter_counts"]["未分类"]["未分章节"] == 3
            assert not any("GROUP BY" in sql for sql in statements)
            with sqlite3.connect(library) as writer:
                writer.execute("UPDATE questions SET difficulty='qiangji' WHERE id=1")
            writer.close()
            # A pinned reader still sees the old snapshot.
            assert _library_stats(session)["qiangji_count"] == 0
        with Session(engine) as session:
            assert _library_stats(session)["qiangji_count"] == 1
            session.connection().exec_driver_sql("DELETE FROM questions")
            assert _library_stats(session)["total_count"] == 0
            session.rollback()
            assert _library_stats(session)["total_count"] == 3
            session.connection().exec_driver_sql("DELETE FROM questions WHERE id=1")
            session.commit()
            assert _library_stats(session)["total_count"] == 2
    finally:
        engine.dispose()


def test_byte_prefilter_keeps_sqlite_literal_and_image_semantics(library):
    with sqlite3.connect(library) as db:
        db.executemany("INSERT INTO questions (id,content) VALUES(?,?)", [
            (10, "函数X 结论100%_ 中文/斜杠"),
            (20, "函数x 结论10000"),
            (30, "图 ![中文说明](/static/uploads/函数图像.png)"),
            (40, "前文\x00函数图像"),
        ])
    db.close()
    with AgentReader(library) as reader:
        for keyword, quick, visible in [
            ("函数x", {10, 20}, {10, 20}),
            ("结论100%_", {10}, {10}),
            ("中文/斜杠", {10}, {10}),
            ("函数图像", {30}, set()),
            ("中文说明", {30}, {30}),
        ]:
            assert {q["id"] for q in reader.search(query=keyword)["items"]} == quick
            for op, expected in [("include", visible), ("exclude", {10, 20, 30, 40} - visible)]:
                result = reader.search(search_rules=[{"field": "content", "operator": op, "keyword": keyword}])
                assert {q["id"] for q in result["items"]} == expected

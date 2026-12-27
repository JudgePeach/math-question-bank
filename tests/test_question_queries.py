"""Snapshot correctness and query work on disposable file-backed SQLite only."""

from datetime import datetime
import sqlite3

import pytest
from sqlalchemy import create_engine, event, select, update
from sqlalchemy.orm import sessionmaker

from mathbank.database import Base, Question
from mathbank import question_queries
from mathbank.question_ordering import sequence_mapping, sequence_order
from mathbank.question_queries import QuestionReadSnapshot, page_questions
from mathbank.question_references import (
    reference_payloads, sync_question_references, sync_question_source_labels,
)
from mathbank.question_search import (
    SQLITE_SEARCH_FUNCTION, apply_question_search, searchable_question_text,
)


@pytest.fixture
def query_store(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'question-query.db'}")
    Base.metadata.create_all(engine)
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA journal_mode=WAL").scalar_one() == "wal"
    sessions = sessionmaker(bind=engine, autoflush=False)
    with sessions() as db:
        db.add_all([
            Question(id=qid, content=f"needle original {qid}", display_order=order,
                     created_at=datetime(2020, 1, 1))
            for qid, order in ((3, 10), (8, 20), (15, 30))
        ])
        db.commit()
    try:
        yield engine, sessions
    finally:
        engine.dispose()


@pytest.mark.parametrize("single_scan", [False, True])
def test_request_reads_keep_one_snapshot_across_another_connection_commit(query_store, single_scan):
    engine, sessions = query_store
    with sessions() as reader:
        snapshot = QuestionReadSnapshot(reader)
        assert snapshot.sequences([15]) == {15: 3}
        with sessions() as writer:
            writer.query(Question).filter_by(id=8).delete(synchronize_session=False)
            writer.execute(update(Question).where(Question.id == 15).values(
                content="needle changed by writer", display_order=1))
            writer.add(Question(id=21, content="needle inserted by writer", display_order=2))
            writer.commit()

        query = apply_question_search(reader.query(Question), "needle", order_plan=snapshot.order_plan)
        result = page_questions(query, snapshot, page=1, page_size=10,
                                descending=False, single_scan=single_scan)
        assert result.total == 3
        assert [(row.id, row.content) for row in result.items] == [
            (3, "needle original 3"), (8, "needle original 8"), (15, "needle original 15"),
        ]
        assert snapshot.sequences([3, 8, 15, 21]) == {3: 1, 8: 2, 15: 3}
        assert snapshot.is_current(reader)
        snapshot.close()
        reader.rollback()

    with sessions() as reader:
        fresh = QuestionReadSnapshot(reader)
        result = page_questions(reader.query(Question), fresh, page=1, descending=False)
        assert [row.id for row in result.items] == [15, 21, 3]
        assert fresh.sequences([3, 8, 15, 21]) == {15: 1, 21: 2, 3: 3}
        fresh.close()


def test_same_transaction_core_write_invalidates_sequence_reuse_without_committing(query_store):
    _engine, sessions = query_store
    with sessions() as reader:
        snapshot = QuestionReadSnapshot(reader)
        assert snapshot.sequences([3]) == {3: 1}
        transaction = reader.get_transaction()
        reader.connection().exec_driver_sql("UPDATE questions SET display_order=50 WHERE id=3")
        assert reader.get_transaction() is transaction
        assert not snapshot.is_current(reader)
        with pytest.raises(RuntimeError):
            snapshot.sequences([3])
        with pytest.raises(RuntimeError):
            page_questions(reader.query(Question), snapshot, page=1)
        # The helper neither publishes nor rolls back its owner's Core write.
        assert reader.execute(select(Question.display_order).where(Question.id == 3)).scalar_one() == 50
        reader.rollback()
    with sessions() as reader:
        assert reader.execute(select(Question.display_order).where(Question.id == 3)).scalar_one() == 10


def test_reference_reader_cannot_revive_snapshot_after_raw_rollback(query_store):
    _engine, sessions = query_store
    with sessions() as writer:
        target = writer.get(Question, 8)
        source = writer.get(Question, 15)
        target.source = "原始回滚教材 | 例1.2"
        source.source = "原始回滚教材 | 例1.3"
        source.answer_markdown = "见例1.2。"
        writer.flush()
        for question in (target, source):
            sync_question_source_labels(writer, question)
        sync_question_references(writer, source)
        writer.commit()

    with sessions() as reader:
        snapshot = QuestionReadSnapshot(reader)
        source = reader.get(Question, 15)
        assert snapshot.sequences([8]) == {8: 2}
        # Do not call is_current here: the reference reader must detect the
        # ended DBAPI transaction before its own compatibility BEGIN.
        reader.connection().exec_driver_sql("ROLLBACK")
        assert not snapshot.raw.in_transaction
        with sessions() as writer:
            writer.query(Question).filter_by(id=3).delete(synchronize_session=False)
            writer.commit()

        reference = reference_payloads(
            reader, [source], seq_mapping={8: 999}, read_snapshot=snapshot,
        )[15][0]
        assert reference["status"] == "resolved"
        assert reference["target_question_id"] == 8
        assert reference["seq_num"] == 1
        assert not snapshot.is_current(reader)
        with pytest.raises(RuntimeError):
            snapshot.sequences([8])


@pytest.mark.parametrize("action", ["snapshot_close", "rollback", "commit", "session_close"])
def test_ended_snapshot_cannot_reuse_numbers(query_store, action):
    _engine, sessions = query_store
    with sessions() as reader:
        snapshot = QuestionReadSnapshot(reader)
        assert snapshot.sequences([8]) == {8: 2}
        if action == "snapshot_close":
            snapshot.close()
        elif action == "session_close":
            reader.close()
        else:
            getattr(reader, action)()
        assert not snapshot.is_current(reader)
        with pytest.raises(RuntimeError):
            snapshot.sequences([8])


def test_no_materialized_capability_falls_back_with_the_same_page(query_store, monkeypatch):
    engine, sessions = query_store
    statements = []

    def record(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    with sessions() as reader:
        snapshot = QuestionReadSnapshot(reader)
        query = apply_question_search(reader.query(Question), "needle", order_plan=snapshot.order_plan)
        expected = page_questions(query, snapshot, page=2, page_size=2, descending=False,
                                  single_scan=False)
        monkeypatch.setattr(question_queries, "supports_materialized_cte", lambda _db: False)
        event.listen(engine, "before_cursor_execute", record)
        try:
            actual = page_questions(query, snapshot, page=2, page_size=2, descending=False,
                                    single_scan=True)
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert (actual.total, actual.page, actual.page_size, actual.total_pages) == (3, 2, 2, 2)
        assert [row.id for row in actual.items] == [row.id for row in expected.items] == [15]
        assert not any("MATERIALIZED" in sql.upper() for sql in statements)
        snapshot.close()


@pytest.mark.parametrize("single_scan", [False, True])
def test_three_matches_keep_first_last_and_clamped_page(query_store, single_scan):
    _engine, sessions = query_store
    with sessions() as reader:
        snapshot = QuestionReadSnapshot(reader)
        query = apply_question_search(reader.query(Question), "needle", order_plan=snapshot.order_plan)
        for requested, actual_page, expected in ((1, 1, [3, 8]), (2, 2, [15]), (3, 2, [15])):
            result = page_questions(query, snapshot, page=requested, page_size=2,
                                    descending=False, single_scan=single_scan)
            assert (result.total, result.page, result.total_pages) == (3, actual_page, 2)
            assert [row.id for row in result.items] == expected
        snapshot.close()


@pytest.mark.parametrize("custom_order", [False, True, "mixed"])
def test_bounded_id_page_uses_existing_order_indexes_without_temporary_sort(query_store, custom_order):
    engine, sessions = query_store
    if not custom_order:
        with sessions() as writer:
            writer.execute(update(Question).values(display_order=None))
            writer.commit()
    elif custom_order == "mixed":
        with sessions() as writer:
            writer.execute(update(Question).where(Question.id == 8).values(display_order=None))
            writer.commit()
    executed = []

    def record(_connection, _cursor, statement, parameters, _context, _many):
        executed.append((statement, parameters))

    with sessions() as reader:
        snapshot = QuestionReadSnapshot(reader)
        event.listen(engine, "before_cursor_execute", record)
        try:
            result = page_questions(reader.query(Question), snapshot, page=2, page_size=2,
                                    descending=False, single_scan=False)
        finally:
            event.remove(engine, "before_cursor_execute", record)
        assert [row.id for row in result.items] == [15]
        id_pages = [(sql, params) for sql, params in executed
                    if "LIMIT" in sql.upper() and "OFFSET" in sql.upper()]
        assert len(id_pages) == 1, executed
        sql, params = id_pages[0]
        plan = reader.connection().exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params).all()
        details = "\n".join(str(row[-1]) for row in plan)
        assert "USE TEMP B-TREE" not in details.upper(), details
        assert ("idx_questions_display_order" if custom_order else "idx_questions_created_at_id") in details
        if custom_order == "mixed":
            assert "MERGE (UNION ALL)" in details
        snapshot.close()


def test_indexed_sequence_ranks_match_full_order_for_ties_nulls_and_large_requests(query_store):
    _engine, sessions = query_store
    all_targets = range(101, 731)
    orders = [None, 150, 150, (1 << 63) - 1]
    with sessions() as writer:
        writer.add_all(Question(id=qid, content="fixture", display_order=orders[qid % len(orders)])
                       for qid in range(101, 701))
        writer.commit()
    with sessions() as reader:
        expected = {qid: rank for rank, qid in enumerate(
            reader.scalars(select(Question.id).order_by(*sequence_order())), 1)}
        snapshot = QuestionReadSnapshot(reader)
        for targets in ([3, 8, 15, 101, 149, 150, 151, 152, 699, 700, 702], all_targets):
            assert snapshot.sequences(targets) == {qid: expected[qid] for qid in targets if qid in expected}
        assert sequence_mapping(reader, order_plan=snapshot.order_plan) == expected
        snapshot.close()


@pytest.mark.parametrize("image", ["", " ![图示](/static/uploads/diagram.png)"])
def test_materialized_search_reduces_projection_work_without_schema_or_data_writes(query_store, image):
    engine, sessions = query_store
    with sessions() as writer:
        writer.add_all(Question(id=qid, content=f"needle original {qid}{image}", display_order=qid)
                       for qid in range(30, 42))
        writer.commit()

    with sessions() as reader:
        if not question_queries.supports_materialized_cte(reader):
            pytest.skip("Installed SQLite has no MATERIALIZED CTE capability")
        reader.rollback()

    def database_state():
        path = engine.url.database
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as connection:
            return (connection.execute("PRAGMA user_version").fetchone()[0], tuple(connection.iterdump()))

    before = database_state()
    calls = []

    def counted(value, keyword):
        calls.append(value)
        return searchable_question_text(value, keyword)

    with sessions() as reader:
        snapshot = QuestionReadSnapshot(reader)
        snapshot.raw.create_function(SQLITE_SEARCH_FUNCTION, 2, counted, deterministic=True)
        query = apply_question_search(reader.query(Question), "needle", order_plan=snapshot.order_plan)
        ordinary = page_questions(query, snapshot, page=3, page_size=3,
                                  descending=False, single_scan=False)
        ordinary_calls = len(calls)
        calls.clear()
        materialized = page_questions(query, snapshot, page=3, page_size=3,
                                     descending=False, single_scan=True)
        assert [row.id for row in materialized.items] == [row.id for row in ordinary.items]
        assert (materialized.total, materialized.page, materialized.total_pages) == (
            ordinary.total, ordinary.page, ordinary.total_pages)
        if image:
            assert 0 < len(calls) < ordinary_calls
            assert all(image in value for value in calls)
        else:
            assert len(calls) == ordinary_calls == 0
        snapshot.close()
    assert database_state() == before


def _ready_ticket(index, sessions, keyword, rules=(), *, timeout=8):
    import time
    until = time.monotonic() + timeout
    with sessions() as reader:
        while time.monotonic() < until:
            ticket = index.before_read(reader, keyword, list(rules))
            if ticket:
                return ticket
            assert not index._retry_at, "supported FTS5 index failed to build"
            time.sleep(.01)
    pytest.fail("index did not become ready")


def _has_fts():
    from contextlib import closing
    with closing(sqlite3.connect(":memory:")) as probe:
        return sqlite3.sqlite_version_info >= (3, 34) and probe.execute(
            "SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()[0]


_needs_fts = pytest.mark.skipif(not _has_fts(), reason="requires FTS5 trigram")


@_needs_fts
def test_pair_index_matches_literal_search_and_rechecks_visible_fields(query_store):
    from mathbank.question_search import apply_question_search_rules
    from mathbank.question_search_index import QuestionSearchIndex
    engine, sessions = query_store
    index = QuestionSearchIndex(engine.url.database, engine)
    with sessions() as db:
        db.add_all([
            Question(content=r'含有平面向量与 $\sqrt{x^2+1}$，100%_Q', review='解法一', tags='讲评'),
            Question(content=r'向量 ![](/static/uploads/秘密路径.png)', answer_markdown='平方根'),
            Question(content='图形与向量', source='模拟卷', answer_markdown=r'$A+B$'),
            Question(content='变量 A"b 题', answer_markdown="平方根"),
            Question(content='B'*133000+'超长内容'),
        ])
        db.commit()
    rules = [{'operator':'include','field':'answer_markdown','keyword':'平方根'},
             {'operator':'exclude','field':'content','keyword':'图形'}]
    try:
        for keyword, rule in [('向量',[]), (r'\SQRT',[]), ('x^2',[]), ('a+b',[]), ('平面 讲评',[]),
                              ('%_q',[]), ('a"B',[]), ('秘密路径',[]), ('超长',[]), ('',rules)]:
            ticket = _ready_ticket(index, sessions, keyword, rule)
            with sessions() as db:
                snap = QuestionReadSnapshot(db)
                query = apply_question_search_rules(apply_question_search(db.query(Question), keyword), rule)
                matches = index.narrow(query, snap, ticket)
                assert matches is not query
                assert [q.id for q in matches.order_by(Question.id)] == [q.id for q in query.order_by(Question.id)]
        with sessions() as db:
            for value in ('', '题', '#3', '12'):
                assert index.before_read(db, value, []) is None
            assert index.before_read(db, '', rules[1:]) is None
    finally:
        index.close()


@_needs_fts
@pytest.mark.parametrize("legacy", [True, False])
def test_pair_index_pins_versions_across_writes_deletes_and_refreshes(query_store, legacy, monkeypatch):
    from mathbank.question_search_index import QuestionSearchIndex
    if legacy:
        monkeypatch.setattr("mathbank.question_search_index._INCREMENTAL", False)
    engine, sessions = query_store
    index = QuestionSearchIndex(engine.url.database, engine)
    try:
        ticket = _ready_ticket(index, sessions, 'new')
        with sessions() as reader:
            snap = QuestionReadSnapshot(reader)
            q = reader.query(Question)
            assert index.narrow(q, snap, ticket).count() == 0
            with engine.begin() as writer:
                writer.exec_driver_sql("update questions set review='new' where id=3")
                writer.exec_driver_sql("delete from questions where id=8")
            assert index.narrow(q, snap, ticket) is q
            assert index.before_read(reader, 'new', []) is None
        with sessions() as reader:
            assert index.before_read(reader, 'new', []) is None
        fresh = _ready_ticket(index, sessions, 'new')
        with sessions() as reader:
            snap = QuestionReadSnapshot(reader)
            q = reader.query(Question)
            assert index.narrow(q, snap, ticket) is q
            assert [item.id for item in index.narrow(q, snap, fresh)] == [3]
            reader.add(Question(content="new"))
            assert index.narrow(q, snap, fresh) is q
        assert index._index.execute("SELECT count(*) FROM stamps").fetchone()[0] == 2
    finally:
        index.close()


@_needs_fts
def test_indexed_list_route_rechecks_membership_without_losing_late_changes(query_store, monkeypatch):
    from threading import Lock
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from mathbank.database import get_db
    from mathbank.question_read_api import create_question_read_routers
    from mathbank.question_search_index import QuestionSearchIndex

    engine, sessions = query_store
    service = QuestionSearchIndex(engine.url.database, engine)
    app = FastAPI()
    app.include_router(create_question_read_routers(get_active_version_code=lambda: 'test',
        metadata_lock=Lock(), search_index=service)[0])

    def session():
        with sessions() as db:
            yield db
    app.dependency_overrides[get_db] = session
    actual = service.narrow
    selected = []

    def check(*args):
        query = actual(*args)
        selected.append(query is not args[0])
        return query

    monkeypatch.setattr(service, "narrow", check)
    try:
        with TestClient(app) as client:
            def search():
                response = client.get('/api/questions', params={'q':'needle', 'page':1, 'page_size':2})
                assert response.status_code == 200
                return response.json()
            cold = search()
            assert cold['total'] == 3
            _ready_ticket(service, sessions, 'needle')
            assert search() == cold and selected == [True]
            with engine.begin() as writer:
                writer.exec_driver_sql("UPDATE questions SET content='changed' WHERE id=8")
            assert search()['total'] == 2
            assert selected == [True]
            _ready_ticket(service, sessions, 'needle')
            assert search()['total'] == 2 and selected == [True, True]
    finally:
        service.close()


@_needs_fts
def test_synthetic_indexed_page_benchmark(tmp_path):
    """Opt-in. Compare the same snapshot query, ID order and ranks at three scales."""
    import os
    from statistics import median
    from time import perf_counter
    from mathbank.question_reads import question_summary_load_options
    from mathbank.question_search_index import QuestionSearchIndex

    if os.getenv("MATHBANK_BENCH_SEARCH") != "1":
        pytest.skip("set MATHBANK_BENCH_SEARCH=1 for disposable 10k/100k/500k libraries")
    path = tmp_path / "search-benchmark.sqlite"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False)

    def row(i):
        tag = "数量积" if i % 191 == 0 else "共线"
        formula = r"$\sqrt{x^2+1}$" if i % 127 == 0 else "$x^2+y^2=1$"
        return (i, i, f"第{i}个例子，已知向量{tag}，求实数 $x$ 的取值范围及 $a_{{{i}}}$ 的表达式。",
                f"解得 {formula}。" * 3, f"数学联考{i%168}", "平面几何" if i % 3 else "函数", "")

    def lookup(term, index):
        start = perf_counter()
        with sessions() as db:
            ticket = index.before_read(db, term, []) if index else None
            snap = QuestionReadSnapshot(db)
            base = db.query(Question).options(*question_summary_load_options())
            filtered = index.narrow(base, snap, ticket) if index else base
            if index:
                assert filtered is not base
            query = apply_question_search(filtered, term, order_plan=snap.order_plan)
            page = page_questions(query, snap, page=2, page_size=20, single_scan=True)
            ids = [q.id for q in page.items]
            result = page.total, page.page, ids, snap.sequences(ids)
            snap.close()
        return result, (perf_counter() - start) * 1000

    start_id = 1
    try:
        for count in (10_000, 100_000, 500_000):
            with engine.begin() as conn:
                for offset in range(start_id, count + 1, 5000):
                    conn.exec_driver_sql(
                        "INSERT INTO questions(id,display_order,content,answer_markdown,source,tags,review) "
                        "VALUES(?,?,?,?,?,?,?)", [row(i) for i in range(offset, min(offset + 5000, count+1))])
            start_id = count + 1
            index = QuestionSearchIndex(path, engine)
            try:
                start = perf_counter()
                _ready_ticket(index, sessions, "数量积", timeout=300)
                size = (index._index.execute("PRAGMA page_count").fetchone()[0]
                        * index._index.execute("PRAGMA page_size").fetchone()[0])
                print(f"{count} build={perf_counter()-start:.2f}s size={size / 2**20:.2f}MiB")
                for term in ("数量积", r"\sqrt{x^2+1}", "模拟", r"平面 数量积 \sqrt"):
                    reference, _ = lookup(term, None)
                    assert lookup(term, index)[0] == reference
                    times = ([], [])
                    for attempt in range(5):
                        for use in (attempt % 2, 1 - attempt % 2):
                            result, elapsed = lookup(term, index if use else None)
                            assert result == reference
                            times[use].append(elapsed)
                    print(f"{count} {term} hits={reference[0]} "
                          f"scan={median(times[0]):.2f}ms index={median(times[1]):.2f}ms")
            finally:
                index.close()
    finally:
        engine.dispose()

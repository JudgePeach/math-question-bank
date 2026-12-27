"""Disposable literal-search postings for large SQLite libraries.

The private contentless FTS database stores character pairs, not question
bodies or results. It can only exclude impossible candidates. SQL still
checks the original fields, image visibility and every inclusion/exclusion.
"""
from __future__ import annotations

from contextlib import closing
from hashlib import sha256
import json
import logging
from pathlib import Path
import sqlite3
import threading
import time

from .question_search import MAX_SEARCH_RULES, _SEQUENCE, normalize_question_search_rules

_LOG = logging.getLogger(__name__)
_BATCH = 128
_LIMIT = 16_384
_MAX_TEXT = 128 * 1024
_DIVIDER = "\x01"
_INCREMENTAL = sqlite3.sqlite_version_info >= (3, 43)


def _expression(keyword, rules):
    # Trigram tokenization of A<sep>B<sep>C includes the tokens A<sep>B
    # and B<sep>C. This also handles two-character Chinese terms and literal
    # TeX syntax without feeding user expressions to the MATCH parser.
    quick = (keyword or "").strip()
    terms = [] if _SEQUENCE.fullmatch(quick) else list(dict.fromkeys(quick.split()))[:MAX_SEARCH_RULES]
    terms.extend(text for _, op, text in normalize_question_search_rules(rules) if op == "include")
    pairs = {}
    for text in terms:
        if "\0" in text:
            continue
        for i in range(min(len(text) - 1, 8)):
            pair = text[i] + _DIVIDER + text[i+1]
            pairs[pair] = None
    return " AND ".join('"' + pair.replace('"', '""') + '"' for pair in list(pairs)[:24])


def _connect(path):
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.05, check_same_thread=False)


def _empty_index():
    out = sqlite3.connect("", check_same_thread=False)
    try:
        delete_option = ", contentless_delete=1" if _INCREMENTAL else ""
        out.executescript(f"""
            PRAGMA cache_size=-8192;
            PRAGMA max_page_count=262144;
            CREATE VIRTUAL TABLE terms USING fts5(body, tokenize='trigram',
                content='', detail=none{delete_option});
            CREATE TABLE stamps(id INTEGER PRIMARY KEY, digest BLOB);
            CREATE INDEX large_rows ON stamps(id) WHERE digest IS NULL;
        """)
        return out
    except Exception:
        out.close()
        raise


def _refresh(db, out, stop):
    # A version change may be a raw SQL update outside the ORM. Compare all
    # live texts in small read transactions, updating only changed postings.
    changed = 0
    last = None
    while not stop.is_set():
        clause, args = ("", ()) if last is None else ("WHERE id>?", (last,))
        with closing(db.execute(
            "SELECT id,content,answer_markdown,review,source,tags FROM questions "
            f"{clause} ORDER BY id LIMIT ?", (*args, _BATCH)
        )) as cursor:
            rows = []
            for qid, *values in cursor:
                if stop.is_set():
                    return
                text = "\n".join(value or "" for value in values)
                rows.append((qid, text if len(text) <= _MAX_TEXT else None))
        # Include the gaps between live IDs so deletions cannot leave hits.
        end = rows[-1][0] if rows else None
        high = " AND id<=?" if end is not None else ""
        old = dict(out.execute("SELECT id,digest FROM stamps WHERE 1 "
                               + ("AND id>?" if last is not None else "") + high,
                               (*args, end) if end is not None else args))
        with out:
            for qid, text in rows:
                if stop.is_set():
                    return
                # An unusually large row is always included in verification.
                stamp = sha256(text.encode()).digest() if text is not None else None
                if qid in old:
                    if old.pop(qid) == stamp:
                        continue
                    out.execute("DELETE FROM terms WHERE rowid=?", (qid,))
                if stamp is not None:
                    out.execute("INSERT INTO terms(rowid,body) VALUES(?,?)",
                                (qid, _DIVIDER.join(text.replace("\0", "\n"))))
                out.execute("INSERT OR REPLACE INTO stamps VALUES(?,?)", (qid, stamp))
                changed += 1
            if old:
                out.executemany("DELETE FROM terms WHERE rowid=?", ((i,) for i in old))
                out.executemany("DELETE FROM stamps WHERE id=?", ((i,) for i in old))
                changed += len(old)
        if end is None:
            return changed
        last = end
        stop.wait(.001)


class QuestionSearchIndex:
    """A lazy per-library index. No writes or schema changes in the library."""

    def __init__(self, path, engine):
        self.path = Path(path).resolve()
        self.engine = engine
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._worker = self._observer = self._index = self._ready = None
        self._retry_at = 0.0
        self._json_available = False

    def _version(self):
        # data_version is meaningful only on the same observing connection.
        return self._observer.execute("PRAGMA data_version").fetchone()[0]

    def before_read(self, db, keyword, rules):
        """Sample *before* the route pins its WAL read transaction."""
        if db.get_bind() is not self.engine or db.in_transaction() or self._stop.is_set():
            return None
        expression = _expression(keyword, rules)
        if not expression:
            return None
        with self._lock:
            if self._stop.is_set() or self._worker or time.monotonic() < self._retry_at:
                return None
            try:
                if self._observer is None:
                    if (sqlite3.sqlite_version_info < (3, 34) or not self.path.is_file()
                            or not self.engine.url.database
                            or Path(self.engine.url.database).resolve() != self.path):
                        return None
                    self._observer = _connect(self.path)
                    try:
                        self._observer.execute("SELECT value FROM json_each('[0]')").fetchone()
                        self._json_available = True
                    except sqlite3.Error:
                        pass  # Small ID lists can still use ordinary bound parameters.
                current = self._version()
                if current == self._ready:
                    return current, expression
                self._ready = None
                self._worker = threading.Thread(target=self._build, args=(current,),
                                                name="mathbank-literal-search", daemon=True)
                self._worker.start()
            except (sqlite3.Error, OSError, RuntimeError):
                self._worker = None
                self._retry_at = time.monotonic() + 60
        return None

    def _build(self, version):
        try:
            # Older FTS5 builds lack deletion from contentless tables.
            # Reconstruct the disposable index on writes in that case.
            if self._index is not None and not _INCREMENTAL:
                self._index.close()
                self._index = None
            if self._index is None:
                self._index = _empty_index()
            with closing(_connect(self.path)) as db:
                _refresh(db, self._index, self._stop)
            with self._lock:
                if not self._stop.is_set() and self._version() == version:
                    self._ready = version
        except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError):
            if self._index is not None:
                self._index.close()
                self._index = None
            self._retry_at = time.monotonic() + 300
            _LOG.warning("关键词索引暂不可用，继续按原文搜索。", exc_info=True)
        finally:
            with self._lock:
                self._worker = None

    def narrow(self, query, snapshot, ticket):
        if not ticket or not snapshot.is_current(query.session):
            return query
        version, expression = ticket
        from sqlalchemy import func, select
        from .database import Question

        try:
            # Do not queue one search behind another or delay any writer.
            if not self._lock.acquire(blocking=False):
                return query
            try:
                if (self._stop.is_set() or self._worker or version != self._ready
                        or self._version() != version):
                    return query
                ids = [row[0] for row in self._index.execute(
                    "SELECT rowid FROM terms WHERE terms MATCH ? UNION ALL "
                    "SELECT id FROM stamps WHERE digest IS NULL LIMIT ?", (expression, _LIMIT + 1))]
            finally:
                self._lock.release()
        except (sqlite3.Error, ValueError):
            return query
        if len(ids) > _LIMIT:
            return query
        if not ids:
            return query.filter(False)
        if len(ids) < 500:
            return query.filter(Question.id.in_(ids))
        if not self._json_available:
            return query
        values = func.json_each(json.dumps(ids)).table_valued("value")
        return query.filter(Question.id.in_(select(values.c.value)))

    def close(self):
        self._stop.set()
        with self._lock:
            worker = self._worker
        if worker:
            worker.join()
        with self._lock:
            for connection in (self._index, self._observer):
                if connection is not None:
                    connection.close()
            self._index = self._observer = self._ready = None

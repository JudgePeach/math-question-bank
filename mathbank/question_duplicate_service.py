"""Indexed persistence and lookup for conservative question duplicate review.

The fingerprint table is rebuildable derived data.  This service keeps all
SQLAlchemy access and image hashing out of the pure comparison module so the
same deterministic rules can be tested without a database or filesystem.
"""

from __future__ import annotations

import hashlib
import json
import time
import datetime as dt
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from itertools import islice
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from PIL import Image, ImageOps
from sqlalchemy import and_, func, literal, select, union_all
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, lazyload, load_only

from mathbank.asset_security import resolve_upload_asset
from mathbank.database import Question, QuestionFingerprint as StoredFingerprint
from mathbank.question_assets import asset_reference_key, display_question_assets, embedded_question_assets
from mathbank.question_duplicates import (
    DUPLICATE_PRIORITY,
    EMPTY_TEXT_BAND,
    FINGERPRINT_VERSION,
    QuestionDuplicateInput,
    QuestionFingerprint,
    build_question_fingerprint,
    compare_question_fingerprints,
    find_batch_duplicate_groups,
)


MAX_RECALL_CANDIDATES = 300
SYNC_BACKFILL_LIMIT = 500
_MAX_BACKFILL_BATCH = 2000
# Content and asset columns consumed by fingerprint_for_question. A reused ID
# or an edit during image decoding must not receive a previous row's index.
_FINGERPRINT_COLUMNS = (
    Question.id, Question.created_at, Question.content, Question.answer_markdown,
    Question.review, Question.question_type, Question._image_paths, Question.tikz_code,
    Question.tikz_reference_image_path, Question._content_tikz_assets, Question._answer_tikz_assets,
)


@dataclass(frozen=True)
class IndexedCandidate:
    question: Question
    fingerprint: QuestionFingerprint
    comparison: object


def _json_list(value: str | None) -> tuple[str, ...]:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError):
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(str(item or "") for item in parsed)


def _normalize_tikz_source(value: str) -> str:
    def strip_comment(raw_line: str) -> str:
        for index, char in enumerate(raw_line):
            if char != "%":
                continue
            slash_count = 0
            cursor = index - 1
            while cursor >= 0 and raw_line[cursor] == "\\":
                slash_count += 1
                cursor -= 1
            if slash_count % 2 == 0:
                return raw_line[:index]
        return raw_line

    lines = []
    for raw_line in str(value or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = strip_comment(raw_line).strip()
        if line:
            lines.append(line)
    return " ".join(" ".join(lines).split())


def tikz_signatures(assets: object, legacy_tikz_code: str = "") -> tuple[str, ...]:
    values = assets if isinstance(assets, list) else []
    signatures: list[str] = []
    for asset in values:
        if not isinstance(asset, Mapping):
            continue
        normalized = _normalize_tikz_source(str(asset.get("tikz_code") or ""))
        if normalized:
            signatures.append(hashlib.sha256(normalized.encode("utf-8")).hexdigest())
    if not signatures:
        normalized = _normalize_tikz_source(legacy_tikz_code)
        if normalized:
            signatures.append(hashlib.sha256(normalized.encode("utf-8")).hexdigest())
    return tuple(signatures)


def _image_roles(content, answer_markdown, image_paths, content_assets, answer_assets, review, legacy_reference):
    """Resolve the actual uses once. Unanchored legacy files still belong to the prompt."""
    if not image_paths:
        return [], []
    paths = display_question_assets(
        image_paths, content, answer_markdown, review, content_assets, answer_assets, legacy_reference,
    )

    def anchors(text, assets):
        keys = {asset_reference_key(path) for path in embedded_question_assets(text)}
        if isinstance(assets, list):
            keys.update(asset_reference_key(asset.get("image_path"))
                        for asset in assets if isinstance(asset, Mapping))
        return keys

    answer = anchors(answer_markdown, answer_assets)
    prompt = anchors(content, content_assets) if answer else set()
    prompt_paths, answer_paths = [], []
    for path in paths:
        key = asset_reference_key(path)
        if not key:
            continue
        if key in answer:
            answer_paths.append(path)
        if key not in answer or key in prompt:
            prompt_paths.append(path)
    return prompt_paths, answer_paths


def select_visible_question_images(
    content: str,
    answer_markdown: str,
    image_paths: Iterable[str],
    content_tikz_assets: object,
    *,
    review: str = "",
) -> list[str]:
    """Select prompt figures when only the prompt's TikZ records are available."""
    paths = [str(path or "").strip() for path in image_paths]
    return _image_roles(content, answer_markdown, paths, content_tikz_assets, [], review, "")[0]


def select_answer_images(answer_markdown: str, image_paths: Iterable[str], answer_tikz_assets: object) -> list[str]:
    """Select answer evidence for callers that only have the answer's structured records."""
    paths = [str(path or "").strip() for path in image_paths]
    return _image_roles("", answer_markdown, paths, [], answer_tikz_assets, "", "")[1]


def prompt_visible_image_paths(question: Question) -> list[str]:
    return _image_roles(
        question.content, question.answer_markdown, question.image_paths, question.content_tikz_assets,
        question.answer_tikz_assets, question.review, question.tikz_reference_image_path,
    )[0]


@lru_cache(maxsize=512)
def _decoded_pixel_signature(
    path_value: str,
    modified_ns: int,
    file_size: int,
) -> str:
    # mtime and size are explicit cache-key fields; the path alone would keep a
    # stale hash when an asset is atomically replaced in place.
    del modified_ns, file_size
    with Image.open(path_value) as source:
        image = ImageOps.exif_transpose(source).convert("RGBA")
        digest = hashlib.sha256()
        digest.update(f"{image.width}x{image.height}:RGBA:".encode("ascii"))
        digest.update(image.tobytes())
        return digest.hexdigest()


def visible_image_signatures(
    references: Iterable[str],
    *,
    uploads_dir: str | Path,
    url_prefix: str,
    readable_asset=None,
) -> tuple[str, ...]:
    """Hash decoded pixels so filenames, EXIF and compression do not affect identity."""

    signatures: list[str] = []
    for reference in references:
        normalized_reference = str(reference or "").strip()
        if not normalized_reference:
            continue
        try:
            path = resolve_upload_asset(
                normalized_reference,
                uploads_dir=uploads_dir,
                url_prefix=url_prefix,
                require_file=readable_asset is None,
            )
            if readable_asset is not None:
                path = readable_asset(path)
            stat = path.stat()
            signatures.append(
                _decoded_pixel_signature(
                    str(path),
                    int(stat.st_mtime_ns),
                    int(stat.st_size),
                )
            )
        except Exception:
            # Preserve figure count while an empty signature forces the pure
            # comparator to report VISUAL_SIGNATURE_PENDING.
            signatures.append("")
    return tuple(signatures)


def duplicate_input_from_fields(
    *, uploads_dir: str | Path, url_prefix: str, content: str, answer_markdown: str,
    question_type: str, image_paths: list[str], content_tikz_assets: list, answer_tikz_assets: list,
    tikz_code: str, tikz_reference_image_path: str, review: str = "", readable_asset=None,
) -> QuestionDuplicateInput:
    """Use the same evidence for a preview, a promoted write and a stored candidate."""
    prompt_paths, answer_paths = _image_roles(
        content, answer_markdown, image_paths, content_tikz_assets, answer_tikz_assets,
        review, tikz_reference_image_path,
    )

    def signatures(paths):
        return visible_image_signatures(
            paths, uploads_dir=uploads_dir, url_prefix=url_prefix, readable_asset=readable_asset,
        )

    return QuestionDuplicateInput(
        content=content,
        answer_markdown=answer_markdown,
        question_type=question_type,
        visible_image_signatures=signatures(prompt_paths),
        tikz_signatures=tikz_signatures(content_tikz_assets, tikz_code),
        answer_asset_signatures=signatures(answer_paths) + tikz_signatures(answer_tikz_assets),
    )


def duplicate_input_for_question(
    question: Question,
    *,
    uploads_dir: str | Path,
    url_prefix: str,
    readable_asset=None,
) -> QuestionDuplicateInput:
    return duplicate_input_from_fields(
        uploads_dir=uploads_dir, url_prefix=url_prefix, readable_asset=readable_asset,
        content=question.content or "", answer_markdown=question.answer_markdown or "",
        question_type=question.question_type or "", image_paths=question.image_paths,
        content_tikz_assets=question.content_tikz_assets, answer_tikz_assets=question.answer_tikz_assets,
        tikz_code=question.tikz_code or "", tikz_reference_image_path=question.tikz_reference_image_path or "",
        review=question.review or "",
    )


def build_prepared_question_fingerprint(*, uploads_dir, url_prefix, **fields) -> QuestionFingerprint:
    """Accept promoted fields directly for callers without an ORM question."""
    return build_question_fingerprint(duplicate_input_from_fields(
        uploads_dir=uploads_dir, url_prefix=url_prefix, **fields,
    ))


def prepare_fingerprint_values(fingerprint: QuestionFingerprint) -> dict[str, object]:
    """Serialize only the index fields, without a database ID or write timestamp."""
    values: dict[str, object] = {
        "fingerprint_version": fingerprint.fingerprint_version,
        "content_revision_hash": fingerprint.content_revision_hash,
        "exact_hash": fingerprint.exact_hash,
        "critical_math_hash": fingerprint.critical_math_hash,
        "answer_hash": fingerprint.answer_hash,
        "simhash_hex": fingerprint.simhash_hex,
        "token_count": fingerprint.token_count,
        "choice_count": fingerprint.choice_count,
        "figure_count": fingerprint.figure_count,
        "visible_image_hashes": json.dumps(
            list(fingerprint.visible_image_signatures), ensure_ascii=False
        ),
        "tikz_hashes": json.dumps(list(fingerprint.tikz_signatures), ensure_ascii=False),
        "status": "ready",
    }
    for band_no, band_value in enumerate(fingerprint.bands):
        values[f"band{band_no}"] = band_value
    for band_no, band_value in enumerate(fingerprint.text_bands):
        values[f"text_band{band_no}"] = band_value
    return values


def upsert_question_fingerprint(
    db: Session,
    question: Question,
    fingerprint: QuestionFingerprint,
) -> None:
    """Use the same version retirement and conflict update for all writes."""
    upsert_question_fingerprints(db, [(question, fingerprint)])


def upsert_question_fingerprints(
    db: Session,
    fingerprints: Iterable[tuple[Question, QuestionFingerprint]],
    *,
    batch_size: int = 128,
) -> None:
    """Store complete fingerprints in bounded batches in the caller's transaction.

    Each question must occur once.  Other algorithm versions are retired just
    as in the single-row writer; no commit or partial-success fallback occurs.
    DBAPI executemany keeps the SQLite parameter count independent of batch
    size, including older SQLite builds shipped on Windows.
    """

    upsert_prepared_fingerprints(db, (
        (question.id, prepare_fingerprint_values(fingerprint))
        for question, fingerprint in fingerprints
    ), batch_size=batch_size)


def upsert_prepared_fingerprints(
    db: Session,
    fingerprints: Iterable[tuple[int, dict[str, object]]],
    *,
    batch_size: int = 128,
) -> None:
    """Write prepared index fields after their question IDs have been assigned."""
    if not isinstance(batch_size, int) or isinstance(batch_size, bool) or not 1 <= batch_size <= 500:
        raise ValueError("fingerprint batch_size must be between 1 and 500")
    iterator = iter(fingerprints)
    seen_question_ids: set[int] = set()
    table = StoredFingerprint.__table__
    statement = sqlite_insert(table)
    statement = statement.on_conflict_do_update(
        index_elements=["question_id", "fingerprint_version"],
        set_={
            column.name: statement.excluded[column.name]
            for column in table.columns
            if column.name not in {"id", "question_id", "fingerprint_version"}
        },
    )
    while batch := list(islice(iterator, batch_size)):
        retired_ids: dict[int, list[int]] = {}
        rows = []
        for question_id, values in batch:
            if question_id is None or question_id in seen_question_ids:
                raise ValueError("fingerprint batch requires distinct persisted questions")
            seen_question_ids.add(question_id)
            retired_ids.setdefault(values["fingerprint_version"], []).append(question_id)
            rows.append({
                **values,
                "question_id": question_id,
                "updated_at": dt.datetime.now(dt.timezone.utc).replace(tzinfo=None),
            })
        for version, question_ids in retired_ids.items():
            db.query(StoredFingerprint).filter(
                StoredFingerprint.question_id.in_(question_ids),
                StoredFingerprint.fingerprint_version != version,
            ).delete(synchronize_session=False)
        db.execute(statement, rows)


def fingerprint_for_question(
    question: Question,
    *,
    uploads_dir: str | Path,
    url_prefix: str,
    readable_asset=None,
) -> QuestionFingerprint:
    return build_question_fingerprint(
        duplicate_input_for_question(
            question,
            uploads_dir=uploads_dir,
            url_prefix=url_prefix,
            readable_asset=readable_asset,
        )
    )


def fingerprint_band_conditions(fingerprint, *, text):
    """Use the same indexed token-length window for regular and supplementary recall."""
    low = max(1, int(fingerprint.token_count * 0.55))
    high = max(low, int(fingerprint.token_count * 1.8) + 4)
    prefix = "text_band" if text else "band"
    for index, value in enumerate(fingerprint.text_bands if text else fingerprint.bands):
        if text and (not value or value == EMPTY_TEXT_BAND):
            continue
        yield index, (
            StoredFingerprint.fingerprint_version == FINGERPRINT_VERSION,
            getattr(StoredFingerprint, f"{prefix}{index}") == value,
            StoredFingerprint.token_count.between(low, high),
        )


def _band_hits(db, fingerprint, *, text, filters, limit):
    """Fetch one extra row per band to signal truncation, never score the extra row."""
    branches = []
    for index, conditions in fingerprint_band_conditions(fingerprint, text=text):
        bounded = (
            select(StoredFingerprint.question_id, literal(index).label("band_no"))
            .where(*conditions, *filters)
            .limit(limit + 1)
            .subquery()
        )
        branches.append(select(bounded.c.question_id, bounded.c.band_no))
    counts, hits = Counter(), Counter()
    if branches:
        for question_id, band_no in db.execute(union_all(*branches)):
            counts[band_no] += 1
            if counts[band_no] <= limit:
                hits[question_id] += 1
    return hits, sum(count > limit for count in counts.values())


def _rank_band_hits(hits, limit):
    ranked = sorted(hits, key=lambda qid: (-hits[qid], qid))
    return ranked[:limit], max(0, len(ranked) - limit)


def recall_question_ids(
    db: Session,
    fingerprint: QuestionFingerprint,
    *,
    exclude_id: int | None = None,
    limit: int = MAX_RECALL_CANDIDATES,
    diagnostics: dict[str, object] | None = None,
) -> list[int]:
    """Use the exact and eight band indexes; never scan question text."""

    safe_limit = max(1, min(int(limit), 1000))
    filters = []
    if exclude_id is not None:
        filters.append(StoredFingerprint.question_id != int(exclude_id))
    exact = db.query(StoredFingerprint.question_id).filter(
        StoredFingerprint.fingerprint_version == FINGERPRINT_VERSION,
        StoredFingerprint.exact_hash == fingerprint.exact_hash, *filters,
    ).limit(safe_limit + 1).all()
    exact_ids = [row[0] for row in exact[:safe_limit]]
    exact_truncated = len(exact) > safe_limit
    if len(exact_ids) == safe_limit:
        near, truncated, dropped = [], 0, int(exact_truncated)
    else:
        hits, truncated = _band_hits(db, fingerprint, text=False, filters=filters, limit=safe_limit)
        for qid in exact_ids:
            hits.pop(qid, None)
        near, dropped = _rank_band_hits(hits, safe_limit - len(exact_ids))
    if diagnostics is not None:
        incomplete = truncated + int(dropped > 0)
        diagnostics.update(
            truncated_band_count=incomplete, exact_truncated=exact_truncated,
            dropped_by_global_budget=dropped, index_complete=incomplete == 0,
        )
    return exact_ids + near


def recall_text_fragment_question_ids(
    db: Session,
    fingerprint: QuestionFingerprint,
    *,
    exclude_id: int | None = None,
    exclude_ids: Iterable[int] = (),
    limit: int = MAX_RECALL_CANDIDATES,
    diagnostics: dict[str, object] | None = None,
) -> list[int]:
    """Recall bounded substring candidates through eight text-fragment indexes."""

    safe_limit = max(1, min(int(limit), 1000))
    excluded = {int(value) for value in exclude_ids}
    if exclude_id is not None:
        excluded.add(int(exclude_id))
    filters = []
    if excluded:
        filters.append(StoredFingerprint.question_id.notin_(excluded))
    hits, truncated = _band_hits(db, fingerprint, text=True, filters=filters, limit=safe_limit)
    ranked, dropped = _rank_band_hits(hits, safe_limit)
    if diagnostics is not None:
        incomplete = truncated + int(dropped > 0)
        diagnostics.update(
            text_truncated_band_count=incomplete, text_dropped_by_global_budget=dropped,
            text_index_complete=incomplete == 0,
        )
    return ranked


def duplicate_candidate_questions(db, question_ids):
    """Neither comparison nor a save conflict needs knowledge-point audit evidence."""
    if not question_ids:
        return []
    return db.query(Question).options(
        lazyload(Question.knowledge_points),
        load_only(*_FINGERPRINT_COLUMNS, Question.source),
    ).filter(Question.id.in_(question_ids)).all()


def duplicate_candidate_preview(question, seq_num, *, include_counts=False):
    """Preserve the compact conflict response and the extended precheck response."""
    content = str(question.content or "")
    images = prompt_visible_image_paths(question)
    preview = {
        "id": question.id, "seq_num": seq_num,
        "content": content[:500], "content_truncated": len(content) > 500,
        "source": question.source or "", "question_type": question.question_type or "",
        "image_paths": images[:4],
    }
    if include_counts:
        preview.update(has_answer=bool((question.answer_markdown or "").strip()), image_count=len(images))
    return preview


def _rank_indexed_candidate_ids(
    db: Session,
    fingerprint: QuestionFingerprint,
    question_ids: Sequence[int],
    *,
    uploads_dir: str | Path,
    url_prefix: str,
    limit: int,
    fingerprint_cache: dict[int, QuestionFingerprint] | None,
    readable_asset=None,
) -> list[IndexedCandidate]:
    questions = duplicate_candidate_questions(db, question_ids)
    ranked: list[IndexedCandidate] = []
    for question in questions:
        candidate_fingerprint = (
            fingerprint_cache.get(question.id) if fingerprint_cache is not None else None
        )
        if candidate_fingerprint is None:
            candidate_fingerprint = fingerprint_for_question(
                question,
                uploads_dir=uploads_dir,
                url_prefix=url_prefix,
                **({"readable_asset": readable_asset} if readable_asset is not None else {}),
            )
            if fingerprint_cache is not None:
                fingerprint_cache[question.id] = candidate_fingerprint
        comparison = compare_question_fingerprints(fingerprint, candidate_fingerprint)
        if comparison.classification == "none":
            continue
        ranked.append(IndexedCandidate(question, candidate_fingerprint, comparison))
    ranked.sort(
        key=lambda item: (
            -DUPLICATE_PRIORITY[item.comparison.classification],
            -item.comparison.score,
            item.question.id,
        )
    )
    return ranked[:limit]


def find_indexed_candidates(
    db: Session,
    fingerprint: QuestionFingerprint,
    *,
    uploads_dir: str | Path,
    url_prefix: str,
    exclude_id: int | None = None,
    limit: int = 5,
    fingerprint_cache: dict[int, QuestionFingerprint] | None = None,
    diagnostics: dict[str, object] | None = None,
) -> list[IndexedCandidate]:
    result_limit = max(1, min(int(limit), 20))
    working_cache = fingerprint_cache if fingerprint_cache is not None else {}
    shared_budget = max(
        20,
        min(MAX_RECALL_CANDIDATES, result_limit * 8),
    )
    primary_budget = (shared_budget + 1) // 2
    primary_diagnostics: dict[str, object] = {}
    primary_ids = recall_question_ids(
        db,
        fingerprint,
        exclude_id=exclude_id,
        limit=primary_budget,
        diagnostics=primary_diagnostics,
    )
    primary_ranked = _rank_indexed_candidate_ids(
        db,
        fingerprint,
        primary_ids,
        uploads_dir=uploads_dir,
        url_prefix=url_prefix,
        limit=result_limit,
        fingerprint_cache=working_cache,
    )
    if diagnostics is not None:
        diagnostics.update(primary_diagnostics)
        diagnostics.update(
            {
                "candidate_budget": shared_budget,
                "primary_candidate_count": len(primary_ids),
                "text_candidate_count": 0,
                "text_fallback_used": False,
                "text_truncated_band_count": 0,
                "text_index_complete": True,
            }
        )
    if primary_ranked:
        return primary_ranked

    remaining_budget = max(0, shared_budget - len(primary_ids))
    if remaining_budget == 0:
        return []
    text_diagnostics: dict[str, object] = {}
    text_ids = recall_text_fragment_question_ids(
        db,
        fingerprint,
        exclude_id=exclude_id,
        exclude_ids=primary_ids,
        limit=remaining_budget,
        diagnostics=text_diagnostics,
    )
    if diagnostics is not None:
        primary_truncated = int(
            primary_diagnostics.get("truncated_band_count") or 0
        )
        text_truncated = int(
            text_diagnostics.get("text_truncated_band_count") or 0
        )
        diagnostics.update(text_diagnostics)
        diagnostics.update(
            {
                "truncated_band_count": primary_truncated + text_truncated,
                "index_complete": bool(
                    primary_diagnostics.get("index_complete", True)
                    and text_diagnostics.get("text_index_complete", True)
                ),
                "text_candidate_count": len(text_ids),
                "text_fallback_used": True,
            }
        )
    return _rank_indexed_candidate_ids(
        db,
        fingerprint,
        text_ids,
        uploads_dir=uploads_dir,
        url_prefix=url_prefix,
        limit=result_limit,
        fingerprint_cache=working_cache,
    )


def exact_duplicate_ids(
    db: Session,
    fingerprint: QuestionFingerprint,
    *,
    exclude_id: int | None = None,
) -> list[int]:
    query = db.query(StoredFingerprint.question_id).filter(
        StoredFingerprint.fingerprint_version == FINGERPRINT_VERSION,
        StoredFingerprint.exact_hash == fingerprint.exact_hash,
    )
    if exclude_id is not None:
        query = query.filter(StoredFingerprint.question_id != int(exclude_id))
    return [row[0] for row in query.limit(50).all()]


def index_status(db: Session) -> dict[str, object]:
    total = int(db.query(func.count(Question.id)).scalar() or 0)
    indexed = int(
        db.query(func.count(StoredFingerprint.question_id))
        .filter(StoredFingerprint.fingerprint_version == FINGERPRINT_VERSION)
        .scalar()
        or 0
    )
    coverage = 1.0 if total == 0 else min(1.0, indexed / total)
    return {
        "ready": indexed >= total,
        "indexed": indexed,
        "total": total,
        "coverage": round(coverage, 6),
        "fingerprint_version": FINGERPRINT_VERSION,
    }


def backfill_missing_fingerprints(
    db: Session,
    *,
    uploads_dir: str | Path,
    url_prefix: str,
    limit: int = SYNC_BACKFILL_LIMIT,
    after_id: int = 0,
    return_cursor: bool = False,
    question_id: int | None = None,
) -> int | tuple[int, int]:
    """Compute outside the write lock, then publish only unchanged, still-missing rows."""
    after_id = max(0, int(after_id))
    missing = db.query(Question).outerjoin(
        StoredFingerprint,
        and_(
            StoredFingerprint.question_id == Question.id,
            StoredFingerprint.fingerprint_version == FINGERPRINT_VERSION,
        ),
    ).filter(Question.id > after_id, StoredFingerprint.question_id.is_(None))
    if question_id is not None:
        missing = missing.filter(Question.id == question_id)
    questions = missing.options(
        lazyload(Question.knowledge_points), load_only(*_FINGERPRINT_COLUMNS),
    ).order_by(Question.id).limit(max(1, min(int(limit), _MAX_BACKFILL_BATCH))).all()
    if not questions:
        return (0, after_id) if return_cursor else 0

    # Keep only the small persistence values, not the token graphs for a whole batch.
    last_id = questions[-1].id
    prepared = {}
    for question in questions:
        original = tuple(getattr(question, column.key) for column in _FINGERPRINT_COLUMNS)
        fingerprint = fingerprint_for_question(question, uploads_dir=uploads_dir, url_prefix=url_prefix)
        prepared[question.id] = (original, prepare_fingerprint_values(fingerprint))

    # SQLite's default SELECT does not acquire a real transaction. Reserve the
    # writer before re-reading scalar columns outside the ORM identity map.
    connection = db.connection()
    if not connection.connection.dbapi_connection.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    ids = list(prepared)
    rows = []
    for start in range(0, len(ids), 500):
        current = missing.with_entities(*_FINGERPRINT_COLUMNS).filter(Question.id.in_(ids[start:start + 500]))
        for row in current:
            original, values = prepared[row[0]]
            if tuple(row) == original:
                rows.append((row[0], values))
    if rows:
        upsert_prepared_fingerprints(db, rows)
    db.commit()
    return (len(rows), last_id) if return_cursor else len(rows)


def rebuild_all_missing_fingerprints(
    session_factory,
    *,
    uploads_dir: str | Path,
    url_prefix: str,
    batch_size: int = 250,
    stop=None,
) -> dict[str, object]:
    """Low-priority, resumable startup backfill with short write transactions."""

    if type(batch_size) is not int or not 1 <= batch_size <= _MAX_BACKFILL_BATCH:
        raise ValueError(f"batch_size must be between 1 and {_MAX_BACKFILL_BATCH}")
    indexed = 0
    last_question_id = 0
    while stop is None or not stop.is_set():
        count = 0
        next_question_id = last_question_id
        for retry in range(3):
            db = session_factory()
            try:
                count, next_question_id = backfill_missing_fingerprints(
                    db,
                    uploads_dir=uploads_dir,
                    url_prefix=url_prefix,
                    limit=batch_size,
                    after_id=last_question_id,
                    return_cursor=True,
                )
                break
            except OperationalError:
                db.rollback()
                if retry == 2:
                    raise
                delay = 0.1 * (retry + 1)
                if stop is None:
                    time.sleep(delay)
                elif stop.wait(delay):
                    break
            finally:
                db.close()
        indexed += count
        # A concurrent save can leave a partially or completely skipped batch.
        # Progress is the last ID examined, not the number of inserts.
        if next_question_id <= last_question_id:
            break
        last_question_id = next_question_id
        time.sleep(0.01)
    db = session_factory()
    try:
        status = index_status(db)
    finally:
        db.close()
    return {**status, "backfilled": indexed}


def batch_local_matches(
    fingerprints: Sequence[QuestionFingerprint],
) -> tuple[dict[int, list[dict[str, object]]], dict[str, object]]:
    scan = find_batch_duplicate_groups(fingerprints)
    matches: dict[int, list[dict[str, object]]] = {
        index: [] for index in range(len(fingerprints))
    }
    for group in scan.groups:
        for pair in group.comparisons:
            payload = pair.comparison.to_dict()
            matches[pair.left_index].append(
                {**payload, "other_index": pair.right_index}
            )
            matches[pair.right_index].append(
                {**payload, "other_index": pair.left_index}
            )
    diagnostics = {
        "index_complete": scan.index_complete,
        "candidate_pair_count": scan.candidate_pair_count,
        "compared_pair_count": scan.compared_pair_count,
        "truncated_bucket_count": scan.truncated_bucket_count,
        "dropped_candidate_pair_count": scan.dropped_candidate_pair_count,
    }
    return matches, diagnostics

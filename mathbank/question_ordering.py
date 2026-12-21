"""Library sequence order, independent of stable question identities."""

from dataclasses import dataclass

from sqlalchemy import column, func, select, union_all

from mathbank.database import Question
from mathbank.question_ranks import MAX_RANK_TARGETS, ranks_for_targets


def assign_append_order(connection, question):
    """New rows stay at the end even after high-ID questions were deleted."""
    if question.display_order is not None:
        return
    question.display_order = next_append_order(connection)


def next_append_order(connection):
    """Find the first free position for a write in the current transaction."""
    # MAX(COALESCE(...)) scans the library. Both extrema below are single
    # seeks in (display_order, rowid), even when most rows have NULL order.
    explicit, legacy = connection.exec_driver_sql(
        "SELECT max(display_order), (SELECT max(id) FROM questions WHERE display_order IS NULL) "
        "FROM questions"
    ).one()
    if explicit is None:
        return None
    return max(explicit, legacy if legacy is not None else explicit) + 1


@dataclass(frozen=True)
class QuestionOrderPlan:
    """Ordering facts valid only within the caller's existing read snapshot."""

    custom: bool
    sequence_key: object
    mixed: bool = False


def read_order_plan(db):
    custom = db.query(Question.id).filter(
        Question.display_order.isnot(None)).limit(1).first() is not None
    if not custom:
        return QuestionOrderPlan(False, Question.id)
    has_null = db.query(Question.id).filter(
        Question.display_order.is_(None)).limit(1).first() is not None
    key = (func.coalesce(Question.display_order, Question.id)
           if has_null else Question.display_order)
    return QuestionOrderPlan(True, key, mixed=has_null)


def sequence_order(*, descending=False, order_plan=None):
    key = (order_plan.sequence_key if order_plan is not None
           else func.coalesce(Question.display_order, Question.id))
    return ((key.desc(), Question.id.desc()) if descending
            else (key.asc(), Question.id.asc()))


def library_list_order(db, *, descending=True, order_plan=None):
    if order_plan is not None:
        if order_plan.custom:
            return sequence_order(descending=descending, order_plan=order_plan)
        return ((Question.created_at.desc(), Question.id.desc()) if descending
                else (Question.created_at.asc(), Question.id.asc()))
    # Keep historical date sorting until an explicit library reorder exists.
    custom = db.query(Question.id).filter(
        Question.display_order.isnot(None)).limit(1).first()
    if custom:
        return sequence_order(descending=descending)
    return ((Question.created_at.desc(), Question.id.desc()) if descending
            else (Question.created_at.asc(), Question.id.asc()))


def ordered_question_ids(query, *, order_plan=None, descending=False, library_list=False):
    """Build a narrow ordered ID query using existing indexes for mixed order."""
    ids = query.enable_eagerloads(False).with_entities(Question.id.label("qid")).order_by(None)
    if order_plan is not None and order_plan.mixed:
        # The display_order index orders explicit values by (display_order, id).
        # Its NULL range orders the remaining rows by id, their effective key.
        positioned = ids.filter(Question.display_order.isnot(None)).add_columns(
            Question.display_order.label("sort_key"))
        legacy = ids.filter(Question.display_order.is_(None)).add_columns(Question.id.label("sort_key"))
        by_key, by_id = column("sort_key"), column("qid")
        order = (by_key.desc(), by_id.desc()) if descending else (by_key.asc(), by_id.asc())
        return union_all(positioned.statement, legacy.statement).order_by(*order)
    order = (library_list_order(query.session, descending=descending, order_plan=order_plan)
             if library_list else sequence_order(descending=descending, order_plan=order_plan))
    return ids.order_by(*order).statement


def question_id_at_sequence(db, number, *, order_plan=None):
    if not 1 <= number < (1 << 63):
        return None
    offset = number - 1
    reverse = False
    if order_plan is not None and offset > 1000:
        # Only use count and seek together in the caller's read snapshot.
        total = db.scalar(select(func.count()).select_from(Question))
        if number > total:
            return None
        if total - number < offset:
            reverse, offset = True, total - number
    ordered = ordered_question_ids(db.query(Question.id), order_plan=order_plan, descending=reverse)
    return db.execute(ordered.offset(offset).limit(1)).scalar()


def sequence_mapping(db, question_ids=None, *, order_plan=None):
    if question_ids is not None:
        ids = {int(qid) for qid in question_ids}
        if not ids:
            return {}
        if len(ids) <= MAX_RANK_TARGETS:
            # Driver SQL bypasses the ORM SELECT's normal flush. Preserve the
            # caller's policy, including Session.no_autoflush and read sessions.
            if db.autoflush and (db.new or db.dirty or db.deleted):
                db.flush()
            return ranks_for_targets(db.connection().exec_driver_sql, ids)
    else:
        ids = None
    # Large exports enumerate the order once, even when they need many IDs.
    statement = ordered_question_ids(db.query(Question.id), order_plan=order_plan)
    return {qid: number for number, qid in enumerate(db.scalars(statement), 1)
            if ids is None or qid in ids}

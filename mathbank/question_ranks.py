"""Indexed SQLite display ranks shared by the ORM and the read-only Agent."""

MAX_RANK_TARGETS = 500  # Leave room under SQLite's legacy 999-variable limit.


def ranks_for_targets(execute, ids, *, has_display_order=True):
    """Number just the targets, counting disjoint index intervals in one snapshot.

    For each adjacent pair of targets count [previous, current], then subtract
    the repeated boundary. Split tied keys so even a long run of equal display
    orders can use the index's implicit rowid. The legacy range uses id twice
    because its effective ordering key is (id, id).
    """
    if not ids:
        return {}
    if len(ids) > MAX_RANK_TARGETS:
        raise ValueError("Too many targets for a single rank query")
    key = "coalesce(display_order,id)" if has_display_order else "id"
    explicit = """
        (SELECT count(*) FROM questions
          WHERE display_order >= t.lo AND display_order < t.hi
            AND (display_order > t.lo OR id >= t.prior_id))
      + (SELECT count(*) FROM questions
          WHERE display_order = t.hi AND id <= t.qid
            AND id >= CASE WHEN t.lo = t.hi THEN t.prior_id ELSE -9223372036854775808 END)
      + """ if has_display_order else ""
    legacy = "display_order IS NULL AND" if has_display_order else ""
    slots = ",".join("?" for _ in ids)
    rows = execute(f"""
        WITH targets AS (
            SELECT id AS qid, {key} AS hi,
                   lag({key}, 1, -9223372036854775808) OVER w AS lo,
                   lag(id, 1, -9223372036854775808) OVER w AS prior_id
              FROM questions WHERE id IN ({slots})
              WINDOW w AS (ORDER BY {key}, id)
        )
        SELECT t.qid, sum({explicit}
               (SELECT count(*) FROM questions
                 WHERE {legacy} id BETWEEN t.lo AND t.hi
                   AND (id,id) >= (t.lo,t.prior_id) AND (id,id) <= (t.hi,t.qid))
               ) OVER w - row_number() OVER w + 1
          FROM targets t WINDOW w AS (ORDER BY t.hi, t.qid)
    """, tuple(ids))
    return {qid: number for qid, number in rows}

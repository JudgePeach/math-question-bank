"""Read-only selection helpers. SQL identifiers come only from the lists below."""

from __future__ import annotations

from collections import namedtuple

GROUP_FIELDS = {
    "type": "question_type", "difficulty": "difficulty", "source": "source",
    "compulsory": "category_compulsory", "chapter": "category_chapter",
    "knowledge": "category_knowledge",
}

Selection = namedtuple("Selection", (
    "clauses params version query fields source matched_codes resolved_points "
    "related_to related_status"
))


def add_paper_filters(reader, clauses, params, *, exclude_ids, exclude_paper_ids, used_in_papers,
                      exclude_related=False):
    """Apply exclusions before counting, paging or sampling. Use actual paper membership."""
    if used_in_papers is None and not exclude_ids and not exclude_paper_ids:
        return
    if used_in_papers is not None or exclude_paper_ids:
        if not reader._has("papers", "paper_questions"):
            raise ValueError("当前题库没有试卷记录，无法核对用题情况")
    # The only callers supply validated lists. Fail closed if an excluded paper or
    # question vanished between a previous tool call and this read transaction.
    excluded, values = [], []
    for ids, table, label in ((exclude_ids, "questions", "题目"), (exclude_paper_ids, "papers", "试卷")):
        if not ids:
            continue
        slots = ",".join("?" for _ in ids)
        if reader._execute(f"SELECT count(*) FROM {table} WHERE id IN ({slots})", ids).fetchone()[0] != len(ids):
            raise ValueError(f"要排除的{label}不存在或编号重复，请重新核对")
        if table == "questions":
            excluded.append(f"SELECT id FROM questions WHERE id IN ({slots})")
        else:
            excluded.append(f"SELECT question_id FROM paper_questions WHERE paper_id IN ({slots})")
        values.extend(ids)
    membership = ("SELECT pq.question_id FROM paper_questions pq JOIN papers p ON p.id=pq.paper_id "
                  "WHERE pq.question_id IS NOT NULL")
    if used_in_papers is True:
        clauses.append(f"q.id IN ({membership})")
    elif used_in_papers is False:
        excluded.append(membership)
    if excluded:
        omitted = " UNION ALL ".join(excluded)
        clauses.append(f"q.id NOT IN (SELECT id FROM questions WHERE id IN ({omitted}))")
        params.extend(values)
        if exclude_related and "association_group_id" in reader.columns:
            clauses.append(
                "coalesce(trim(q.association_group_id),'') NOT IN "
                f"(SELECT trim(association_group_id) FROM questions WHERE id IN ({omitted}) "
                "AND trim(association_group_id) <> '')")
            params.extend(values)


def add_date_filters(reader, clauses, params, *, since, until, papers=False):
    """Dates are local calendar days, for either question intake or paper saves."""
    if since is not None or until is not None:
        column = "p.created_at" if papers else "q.created_at"
        label = "保存" if papers else "入库"
        from datetime import date, timedelta

        if not papers and "created_at" not in reader.columns:
            raise ValueError("当前题库没有入库时间")
        try:
            first = date.fromisoformat(since) if since is not None else None
            last = date.fromisoformat(until) if until is not None else None
            if (first and first.isoformat() != since) or (last and last.isoformat() != until):
                raise ValueError
            if first and last and first > last:
                raise ValueError
            # Stored datetimes are UTC. End dates include their entire local
            # day, including subsecond timestamps immediately before midnight.
            # Keep an indexed bound as well as the hour check on the boundary
            # date. This accepts both a space and 'T' as the date separator.
            if first:
                start = first - timedelta(days=1)
                clauses.append(f"{column} >= ? AND ({column} >= ? OR substr({column},12,2) >= '16')")
                params.extend((start.isoformat(), first.isoformat()))
            if last:
                stop = last + timedelta(days=1)
                clauses.append(f"{column} < ? AND ({column} < ? OR substr({column},12,2) < '16')")
                params.extend((stop.isoformat(), last.isoformat()))
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f"{label}日期须为 YYYY-MM-DD，开始日期不能晚于结束日期") from exc


def add_content_filters(reader, clauses, params, *, since, until, has_answer, has_review, unlabeled):
    """Add optional local-day and presence predicates before long-text searches."""
    add_date_filters(reader, clauses, params, since=since, until=until)
    if unlabeled:
        if "question_knowledge_points" not in reader.tables:
            raise ValueError("当前题库没有知识点标注表")
        clauses.append("NOT EXISTS (SELECT 1 FROM question_knowledge_points r WHERE r.question_id=q.id)")
    if has_answer is not None or has_review is not None:
        # Same whitespace handling as the has_answer and has_review fields.
        reader.connection.create_function("mathbank_nonblank", 1, lambda x: bool(str(x or "").strip()),
                                          deterministic=True)
        for column, expected in (("answer_markdown", has_answer), ("review", has_review)):
            if expected is not None:
                if type(expected) is not bool:
                    raise ValueError("答案和评析筛选须为布尔值")
                if column in reader.columns:
                    clauses.append(f"mathbank_nonblank(q.{column})=?")
                    params.append(expected)
                elif expected:
                    clauses.append("0=1")


def _where(selection):
    return " WHERE " + " AND ".join(selection.clauses) if selection.clauses else ""


def grouped_counts(reader, selection, group_by, page, limit):
    """Count the entire selection without loading question rows, ranks or assets."""
    base = " FROM questions q" + _where(selection)
    if group_by is None:
        return {"total": reader._execute("SELECT count(*)" + base, selection.params).fetchone()[0]}
    if (not isinstance(group_by, (list, tuple)) or not 1 <= len(group_by) <= 2
            or any(key not in GROUP_FIELDS for key in group_by) or len(set(group_by)) != len(group_by)):
        raise ValueError("请选择一到两个不同的分组字段")
    if limit == -1 and page != 1:
        raise ValueError("列出全部分组时只支持第 1 页")
    if limit != -1 and not 1 <= limit <= 100:
        raise ValueError("每页分组数须为 1 至 100，或用 -1 列出全部分组")

    expressions, params = [], []
    for key in group_by:
        column = GROUP_FIELDS[key]
        if column.startswith("category_") and selection.version != reader.active_version_code:
            if "question_curriculums" not in reader.tables:
                raise ValueError("当前题库没有指定教材版本的定位")
            # One mirror per (question, version). Missing mirrors stay unclassified.
            expr = (f"(SELECT c.{key} FROM question_curriculums c "
                    "WHERE c.question_id=q.id AND c.version_code=? LIMIT 1)")
            params.append(selection.version)
        elif column in reader.columns:
            expr = f"q.{column}"
        else:
            raise ValueError(f"当前题库不支持按 {key} 分组")
        expressions.append(f"NULLIF({expr},'')")
    positions = ",".join(str(i + 1) for i in range(len(expressions)))
    sql = ("SELECT " + ",".join(expressions) + ",count(*) AS n" + base +
           f" GROUP BY {positions} ORDER BY n DESC,{positions}")
    groups, total, group_count = [], 0, 0
    start = (page - 1) * limit
    for row in reader._execute(sql, [*params, *selection.params]):
        if limit == -1 or start <= group_count < start + limit:
            groups.append({**dict(zip(group_by, row)), "count": row[-1]})
        total += row[-1]
        group_count += 1
    pages = 1 if limit == -1 else max(1, (group_count + limit - 1) // limit)
    return {"total": total, "group_by": list(group_by), "group_count": group_count,
            "groups": groups, "page": page, "page_size": limit, "total_pages": pages,
            "next_page": page + 1 if page < pages else None, "truncated": page < pages}


def sample_ids(reader, selection, size, seed):
    """Uniformly sample the complete filtered population, independent of query plans."""
    from array import array
    import random

    if seed is None:
        seed = str(random.SystemRandom().getrandbits(64))
    if not isinstance(seed, str) or not seed.strip() or len(seed) > 128:
        raise ValueError("随机种子须为 1 至 128 个字符")
    # Explicit order keeps a fixed seed stable across different SQLite plans.
    sql = "SELECT q.id FROM questions q" + _where(selection) + " ORDER BY q.id"
    ids = array("q", (row[0] for row in reader._execute(sql, selection.params)))
    return len(ids), random.Random(seed).sample(ids, min(size, len(ids))), seed

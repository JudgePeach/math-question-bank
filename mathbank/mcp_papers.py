"""Read-only paper history, quota matching, and explicit desktop draft handoff."""
from __future__ import annotations

from collections import Counter
import json
import random

from pydantic import Field

from mathbank.agent_selection import add_date_filters
from mathbank.curriculums import DEFAULT_QUESTION_TYPES
from mathbank.mcp_intake import Token
from mathbank.mcp_paper_drafts import (
    MAX_PAPER_SIZE, PaperInput, PaperType, draft_input, read_selection, selection_hash, stage_paper,
)
from mathbank.mcp_tools import Arguments, Number, Page, PaperScope, QuestionCriteria, Size, brief_question
from mathbank.mcp_workspace import WorkspaceError
from mathbank.question_types import EXAM_19_STARTS, numbered_paper_sections


class SearchPapers(Arguments):
    query: str = Field("", max_length=200, description="标题或副标题包含的文字")
    paper_type: PaperType | None = None
    since: str | None = Field(None, max_length=10, description="北京时间保存首日 YYYY-MM-DD，含当天")
    until: str | None = Field(None, max_length=10, description="北京时间保存末日 YYYY-MM-DD，含当天")
    page: Page = 1
    page_size: Size = 10


class GetPaper(Arguments):
    paper_id: Number | None = Field(None, description="已保存的试卷 ID，与 draft_id 二选一")
    draft_id: Token | None = Field(None, description="stage_paper 返回的暂存编号")
    page: Page = 1
    page_size: Size = 20


class Quota(QuestionCriteria):
    label: str = Field("", max_length=60, description="分组备注，不参与匹配")
    count: int = Field(ge=1, le=MAX_PAPER_SIZE, description="本组需要几道题")
    score: int = Field(5, ge=0, le=100, description="本组每题分值")


class PlanPaper(PaperScope):
    groups: list[Quota] = Field(min_length=1, max_length=20, description="每组写 count、score 及筛选条件，总计最多 100 题")
    avoid_related: bool = Field(True, description="同变式组最多选一道，同时避开排除题的变式。仅依据已有变式关联")
    seed: str | None = Field(None, min_length=1, max_length=128, description="相同库、条件和运行环境下复现选题")


PAPER_TOOLS = {
    "search_papers": (SearchPapers, "按标题、模板或保存日期查正式试卷，最新在前。排除旧卷用题时取 paper_id。"),
    "get_paper": (GetPaper, "查看一份已保存试卷或助手暂存选题的题型、分值、当前网页题号与题库摘要。留意本卷改题标记。"),
    "plan_paper": (PlanPaper, "按多组考点、题型、难度和分值一次选题，自动协调重叠候选，返回缺口。只读。先核对题文和配图，满足要求后可把 selection 各字段原样传给 stage_paper 或 export_paper。"),
    "stage_paper": (PaperInput, "仅按用户要求把题单暂存到「试卷记录 → 助手选题」，供教师载入选题篮继续编辑。每题 0–100 分。不保存正式试卷，不改当前卷面。"),
}


def _page(total, args):
    pages = max(1, (total + args.page_size - 1) // args.page_size)
    return {"total": total, "page": args.page, "page_size": args.page_size,
            "total_pages": pages, "next_page": args.page + 1 if args.page < pages else None}


def _require_history(reader):
    if not reader._has("papers", "paper_questions"):
        raise WorkspaceError("当前题库没有试卷记录表，无法读取历史试卷。")


def _search_papers(reader, args):
    _require_history(reader)
    clauses, params = [], []
    if args.query:
        clauses.append("(instr(lower(p.title),lower(?))>0 OR instr(lower(p.subtitle),lower(?))>0)")
        params.extend([args.query, args.query])
    if args.paper_type:
        clauses.append("p.paper_type=?")
        params.append(args.paper_type)
    add_date_filters(reader, clauses, params, since=args.since, until=args.until, papers=True)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    total = reader._execute("SELECT count(*) FROM papers p" + where, params).fetchone()[0]
    rows = reader._execute(
        "SELECT p.id AS paper_id,p.title,p.subtitle,p.paper_type,p.created_at AS created_at_utc,p.total_score,"
        "(SELECT count(*) FROM paper_questions pq WHERE pq.paper_id=p.id) AS question_count "
        "FROM papers p" + where + " ORDER BY p.created_at DESC,p.id DESC LIMIT ? OFFSET ?",
        [*params, args.page_size, (args.page - 1) * args.page_size])
    return {**_page(total, args), "items": [dict(row) for row in rows]}


def _saved(reader, paper_id):
    _require_history(reader)
    row = reader._execute(
        "SELECT id AS paper_id,title,subtitle,paper_type,total_score,created_at AS created_at_utc,metadata_json "
        "FROM papers WHERE id=?", (paper_id,)).fetchone()
    if not row:
        raise WorkspaceError("找不到这份已保存试卷，请重新查找。")
    result = dict(row)
    try:
        metadata = json.loads(result.pop("metadata_json") or "{}")
    except (ValueError, RecursionError):
        metadata = None
    overrides = metadata.get("question_overrides", {}) if isinstance(metadata, dict) else None
    if not isinstance(overrides, dict):
        result["layout_unavailable"] = True
        overrides = {}
    rows = reader._execute(
        "SELECT pq.question_id AS id,pq.score,q.question_type FROM paper_questions pq "
        "LEFT JOIN questions q ON q.id=pq.question_id WHERE pq.paper_id=? ORDER BY pq.order_index,pq.id LIMIT 201",
        (paper_id,)).fetchall()
    if len(rows) > 200:
        raise WorkspaceError("历史试卷超过 200 题，请在网页查看。")
    types = reader.metadata.get("question_types") or DEFAULT_QUESTION_TYPES
    # Number the entire saved paper before slicing a page. A partially filled
    # exam_19 still starts each section at its printed number.
    sections = numbered_paper_sections(
        ((row["question_type"], row) for row in rows), result["paper_type"], types,
        metadata.get("section_order") if isinstance(metadata, dict) else None,
    )
    numbered = [(row, number) for _, section, first in sections for number, row in enumerate(section, first)]
    if len(numbered) < len(rows):
        # An old exam may contain a missing or unsupported type. Do not drop
        # the saved slot or invent a number that is absent from the printout.
        numbered.extend((row, None) for row in rows if row["question_type"] not in EXAM_19_STARTS)
    entries = []
    for row, number in numbered:
        extra = overrides.get(str(row["id"]))
        entries.append({**dict(row), "paper_number": number,
                        "has_content_override": isinstance(extra, dict) and bool(extra.get("content_override"))})
    result.update(has_content_overrides=any(e["has_content_override"] for e in entries),
                  note="题号和题干摘要来自当前题库。has_content_override 为真时，卷内另有改写，请到网页核对。")
    return result, entries


def _get_paper(reader, args):
    if (args.paper_id is None) == (args.draft_id is None):
        raise WorkspaceError("请提供 paper_id 或 draft_id 中的一项。")
    if args.draft_id:
        paper = draft_input(args.draft_id)
        data, _ = read_selection(reader, paper, profile="candidate")
        result = dict(title=paper.title, subtitle=paper.subtitle, paper_type=paper.paper_type,
                      draft_id=args.draft_id, total_score=sum(paper.scores), status="staged")
        entries = [dict(id=e["question"]["id"], score=e["score"], paper_number=number,
                        question_type=e["question"]["question_type"]) for number, e in enumerate(data, 1)]
        by_id = {e["question"]["id"]: e["question"] for e in data}
    else:
        result, entries = _saved(reader, args.paper_id)
        by_id = None
    start = (args.page - 1) * args.page_size
    page = entries[start:start + args.page_size]
    if by_id is None:
        ids = list(dict.fromkeys(e["id"] for e in page))
        items = reader.get_questions(ids=ids, profile="candidate")["items"] if ids else []
        by_id = {q["id"]: q for q in items}
    result.update(_page(len(entries), args))
    result["type_counts"] = dict(Counter(e["question_type"] or "unknown" for e in entries))
    result["items"] = [
        {**entry, **(brief_question(by_id[entry["id"]]) if entry["id"] in by_id else {"missing": True})}
        for entry in page
    ]
    for item in result["items"]:
        if not item.get("missing"):
            item["main_points"] = [{"code": p["code"], "name": p["name"], "status": p["status"]}
                                   for p in by_id[item["id"]]["knowledge_points"] if p["role"] == "main"]
    return result


def _pool(reader, criteria, scope, limit, rng, cancelled):
    """Sample interchangeable keys, not full questions. Keep one candidate per variant group."""
    selection = reader._selection(**criteria, **scope)
    related = scope["exclude_related"] and "association_group_id" in reader.columns
    where = " WHERE " + " AND ".join(selection.clauses) if selection.clauses else ""
    column = ",trim(q.association_group_id)" if related else ""
    cursor = reader._execute(f"SELECT q.id{column} FROM questions q{where} ORDER BY q.id", selection.params)
    candidates, variants = [], {}
    count = 0
    for count, row in enumerate(cursor, 1):
        if count % 2048 == 0 and cancelled():
            raise WorkspaceError("已取消选题。")
        key = row[1] if related else None
        if not key:
            candidates.append(row[0])
            continue
        # Reservoir sample one representative per known group within this quota.
        n, chosen = variants.get(key, (0, None))
        variants[key] = (n + 1, row[0] if n == 0 or rng.randrange(n + 1) == 0 else chosen)
    candidates.extend(variants)
    # For N slots any N distinct keys of a larger pool suffice: at most N-1
    # can be claimed by other slots. Keep only those keys for matching.
    keys = rng.sample(candidates, min(limit, len(candidates)))
    pairs = [(key, variants[key][1] if isinstance(key, str) else key) for key in keys]
    return pairs, count, len(candidates)


def _match(pools, quotas):
    """Maximum cardinality bipartite matching. A flexible slot can move for a narrower one."""
    slots = [group for group, count in enumerate(quotas) for _ in range(count)]
    owners, chosen = {}, {}

    def assign(slot, seen):
        for key, qid in pools[slots[slot]]:
            if key in seen:
                continue
            seen.add(key)
            if key not in owners or assign(owners[key], seen):
                owners[key] = slot
                chosen[slot] = qid
                return True
        return False

    for slot in sorted(range(len(slots)), key=lambda s: len(pools[slots[s]])):
        assign(slot, set())
    groups = [[] for _ in quotas]
    for slot in sorted(chosen):
        groups[slots[slot]].append(chosen[slot])
    return groups


def _plan(reader, args, cancelled):
    target = sum(group.count for group in args.groups)
    if target > MAX_PAPER_SIZE:
        raise WorkspaceError(f"各组共计最多 {MAX_PAPER_SIZE} 道题。")
    seed = args.seed or str(random.SystemRandom().getrandbits(64))
    rng = random.Random(seed)
    scope = args.model_dump(exclude={"groups", "seed", "avoid_related"})
    scope["exclude_related"] = args.avoid_related
    summaries, pools, cache = [], [], {}
    for n, group in enumerate(args.groups, 1):
        if cancelled():
            raise WorkspaceError("已取消选题。")
        criteria = group.model_dump(exclude={"label", "count", "score"})
        key = json.dumps(criteria, ensure_ascii=False, sort_keys=True)
        if key not in cache:
            cache[key] = _pool(reader, criteria, scope, target, rng, cancelled)
        pairs, count, distinct = cache[key]
        pools.append(pairs)
        summaries.append({"group": n, "label": group.label, "requested": group.count, "score": group.score,
                          "candidate_count": count, "distinct_count": distinct})
    matched = _match(pools, [g.count for g in args.groups])
    ids, scores = [], []
    for group, picks in zip(summaries, matched):
        ids.extend(picks)
        scores.extend([group["score"]] * len(picks))
        group.update(ids=picks, selected=len(picks), shortfall=group["requested"] - len(picks))
    items = reader.get_questions(ids=ids, profile="candidate", include_paper_revision=True)["items"] if ids else []
    result = {"groups": summaries, "items": [brief_question(q) for q in items], "requested": target,
              "selected": len(ids), "total_score": sum(scores), "complete": target == len(ids), "seed": seed,
              "avoid_related": args.avoid_related, "associations_available": "association_group_id" in reader.columns}
    if result["complete"]:
        result["selection"] = {"ids": ids, "scores": scores, "selection_sha256": selection_hash(items, scores)}
    else:
        result["note"] = "题量不足或组间候选重叠。请报告各组缺口，不要自动放宽条件或当成完整试卷。"
    return result


def paper_tool(reader, args, cancelled):
    if isinstance(args, SearchPapers):
        return _search_papers(reader, args)
    if isinstance(args, GetPaper):
        return _get_paper(reader, args)
    if isinstance(args, PlanPaper):
        return _plan(reader, args, cancelled)
    return stage_paper(reader, args, cancelled)

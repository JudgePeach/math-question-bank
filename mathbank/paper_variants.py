"""Read-only, bounded retrieval and comparison for one Paper Studio question."""

from itertools import zip_longest

from sqlalchemy import case, func, or_

from .database import KnowledgePoint, Question, QuestionFingerprint, QuestionKnowledgePoint
from .paper_selection import (
    MAX_CANDIDATES, _content_key, excluded_content_keys, has_question_material, usable_candidate_filter,
)
from .paper_selection_ai import review_revision
from .paper_variant_evidence import compare, profile
from .question_duplicate_service import recall_question_ids, recall_text_fragment_question_ids
from .question_duplicates import FINGERPRINT_VERSION, build_question_fingerprint
from .question_reads import question_summary_load_options
from .question_references import reference_payloads


MAX_VARIANTS = 12
MAX_AI_PAIRS = 8


def _indexed_neighbors(query, seed, clues):
    """Reserve space for each independent index before comparing any solutions."""
    db = query.session
    ids = query.enable_eagerloads(False).with_entities(Question.id)
    pools = []
    if (seed.association_group_id or "").strip():
        pools.append([qid for qid, in ids.filter(Question.association_group_id == seed.association_group_id)
                      .order_by(Question.id).limit(24)])
    if 0 < len(seed.content) <= 24000:
        fingerprint = build_question_fingerprint({"content": seed.content})
        near = recall_question_ids(db, fingerprint, exclude_id=seed.id, limit=80)
        fragments = recall_text_fragment_question_ids(db, fingerprint, exclude_id=seed.id, limit=80)
        hits = list(dict.fromkeys(qid for pair in zip_longest(fragments, near) for qid in pair if qid))
        if hits:
            allowed = {qid for qid, in ids.filter(Question.id.in_(hits))}
            pools.append([qid for qid in hits if qid in allowed])

    # SQL only prioritizes literal hints inside an indexed topic or section.
    # The actual comparison below checks both sides, context and negations.
    terms = [entry["term"] for entry in (*clues.pitfalls.values(), *clues.methods.values())][:4]
    order = []
    if terms:
        order.append(or_(*(func.instr(column, term) > 0 for term in terms
                           for column in (Question.review, Question.answer_markdown))).desc())
    order.extend(((Question.question_type == seed.question_type).desc(), Question.id.desc()))
    codes = list(clues.main) + list(clues.auxiliary)
    if codes:
        point = QuestionKnowledgePoint
        common = db.query(point.question_id, func.sum(case(
            (point.point_code.in_(list(clues.main)) & (point.role == "main"), 3), else_=1
        )).label("weight")).filter(point.point_code.in_(codes)).group_by(point.question_id).subquery()
        pools.append([qid for qid, in ids.join(common, common.c.question_id == Question.id)
                      .order_by(common.c.weight.desc(), *order).limit(MAX_CANDIDATES)])
    # A modelling problem might use 错位相减 without carrying a sequence
    # label. Look up the named operation in the small catalogue, then use the
    # existing point index to reach worked examples in other sections.
    named = [name for name in clues.methods if len(name) >= 3][:4]
    if named:
        other_codes = db.query(KnowledgePoint.code).filter(
            or_(*(KnowledgePoint.name.contains(name, autoescape=True) for name in named)),
            KnowledgePoint.code.notin_(codes)).order_by(KnowledgePoint.code).limit(24)
        related = db.query(QuestionKnowledgePoint.question_id).filter(
            QuestionKnowledgePoint.point_code.in_(other_codes.statement))
        pools.append([qid for qid, in ids.filter(Question.id.in_(related.statement))
                      .order_by(*order).limit(MAX_CANDIDATES)])
    if seed.category_knowledge or seed.category_chapter:
        nearby = ids
        if seed.category_knowledge:
            nearby = nearby.filter(Question.category_knowledge == seed.category_knowledge)
        if seed.category_chapter:
            nearby = nearby.filter(Question.category_chapter == seed.category_chapter)
        if seed.category_compulsory:
            nearby = nearby.filter(Question.category_compulsory == seed.category_compulsory)
        pools.append([qid for qid, in nearby.order_by(*order).limit(MAX_CANDIDATES)])
    elif not codes:
        # Unclassified legacy imports can lack both indexes. Only inspect a
        # bounded neighborhood. Proximity itself never counts as a match.
        for predicate, direction in ((Question.id < seed.id, Question.id.desc()),
                                     (Question.id > seed.id, Question.id.asc())):
            window = db.query(Question.id).filter(predicate).order_by(direction).limit(MAX_CANDIDATES)
            pools.append([qid for qid, in ids.filter(Question.id.in_(window.statement))
                          .order_by(direction)])
    return list(dict.fromkeys(qid for row in zip_longest(*pools) for qid in row if qid))[:MAX_CANDIDATES]


def _exact_hashes(db, ids):
    # Stored exact_hash covers normalized questions and options, not pixels.
    fp = QuestionFingerprint
    return dict(db.query(fp.question_id, fp.exact_hash).filter(
        fp.fingerprint_version == FINGERPRINT_VERSION, fp.status == "ready", fp.figure_count == 0,
        fp.exact_hash != "", fp.question_id.in_(ids)).all())


def variant_candidates(query, seed, excluded_ids):
    """Rank within scope, de-duplicate after ranking, never fill with weak hits."""
    db = query.session
    blocked = {seed.id, *excluded_ids}
    clues = profile(seed)
    scoped = query.filter(Question.id.notin_(blocked), usable_candidate_filter())
    ids = _indexed_neighbors(scoped, seed, clues)
    if not ids:
        return [], 0
    ranked = []
    for q in db.query(Question).options(*question_summary_load_options()).filter(Question.id.in_(ids)):
        if not has_question_material(q):
            continue
        linked = bool((seed.association_group_id or "").strip()) and seed.association_group_id == q.association_group_id
        score, evidence = compare(clues, profile(q), linked=linked)
        # A shared primary point on its own is a possible lead for the optional
        # semantic review. It is never enough to show a local recommendation.
        if evidence["reasons"] or evidence["common_points"]:
            ranked.append((score, q, evidence))
    ranked.sort(key=lambda item: (-item[0], item[1].usage_count or 0, item[1].id))
    exact = _exact_hashes(db, [*blocked, *ids])
    seen = {exact[qid] for qid in blocked if qid in exact}
    seen.update(excluded_content_keys(db, list(blocked)))
    distinct = []
    for _, q, evidence in ranked:
        key = _content_key(q)
        if key in seen or exact.get(q.id) in seen:
            continue
        seen.add(key)
        if q.id in exact:
            seen.add(exact[q.id])
        distinct.append((q, evidence))
    return distinct, len(ids)


def variant_response(db, snapshot, version, seed, ranked, count):
    selected = [(q, match) for q, match in ranked if match["reasons"]][:MAX_VARIANTS]
    questions = [seed] + [q for q, _ in selected]
    numbers = snapshot.sequences([q.id for q in questions])
    refs = reference_payloads(db, questions, read_snapshot=snapshot)

    def preview(q):
        return {**q.to_summary_dict(version, compact_knowledge_points=True),
                "seq_num": numbers.get(q.id), "answer_markdown": q.answer_markdown,
                "review": q.review, "answer_tikz_assets": q.answer_tikz_assets,
                "question_references": refs.get(q.id, []), "selection_revision": review_revision(q)}

    return {"status": "success", "seed": preview(seed), "candidate_count": count,
            "review_count": min(MAX_AI_PAIRS, len(ranked)),
            "data": [{**preview(q), "variant_match": match} for q, match in selected]}


def prepare_variant_review(seed, ranked, provider):
    """One small batch. Never omit part of a long solution to fit the budget."""
    from .paper_selection_ai import prepare_full_review
    from .question_assets import image_reference_spans
    from .source_comments import strip_source_attribution_comment

    questions, remaining = {}, 48000
    for question in [seed, *(q for q, _ in ranked[:MAX_AI_PAIRS])]:
        answer, review = question.answer_markdown or "", question.review or ""
        size = len(question.content) + len(answer) + len(review)
        if (size > min(12000, remaining) or any(image_reference_spans(answer, local_only=False))
                or any(image_reference_spans(review, local_only=False))):
            continue
        questions[question.id] = question
        remaining -= size
    if seed.id not in questions:
        raise ValueError("原题过长或解析、评析含图，无法完整对照。可继续查看本地结果。")
    full, images, hashes, _ = prepare_full_review(list(questions.values()), provider)
    items = []
    for item in full:
        if item["eligible_for_ai_final"]:
            q = questions[item["id"]]
            items.append({"id": q.id, "stem": item["stem"],
                          "answer_markdown": strip_source_attribution_comment(q.answer_markdown or ""),
                          "review": strip_source_attribution_comment(q.review or "")})
    if len(items) < 2 or items[0]["id"] != seed.id:
        raise ValueError("原题或候选资料无法完整提供，请检查题图、模型识图能力和文字长度。")
    return items, images, hashes

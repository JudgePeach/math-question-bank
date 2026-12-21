"""Blueprint matching uses only in-memory questions and isolated SQLite."""

from itertools import permutations
from random import Random

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from mathbank.database import Base, KnowledgePoint, Question, QuestionKnowledgePoint
from mathbank.paper_blueprint import allocate_blueprint, collect_blueprint_candidates, parse_blueprint
from mathbank.paper_selection import MAX_CANDIDATES, _content_key


@pytest.mark.parametrize("invalid", [
    {}, "3道", [None], [{}], [{"count": 2}], [{"count": True, "difficulty": "normal"}],
    [{"count": -1, "chapter": "A"}], [{"count": 1, "chapter": " " * 101}],
    [{"count": 1, "chapter": "A", "unknown": "B"}], [{"count": 1, "chapter": []}],
    [{"count": 1, "chapter": "A"}] * 11, [{"count": 16, "chapter": "A"}] * 2,
])
def test_invalid_blueprint_is_rejected(invalid):
    with pytest.raises(ValueError):
        parse_blueprint(invalid)


def test_normalization_and_optional_rows():
    assert parse_blueprint(None) == parse_blueprint([]) == []
    row, = parse_blueprint([{"count": 30, "chapter": " A ", "knowledge_point_code": "K"}])
    assert row == {"count": 30, "compulsory": "", "chapter": "A", "knowledge": "",
                   "question_type": "", "difficulty": "", "knowledge_point_code": "K"}


def test_cross_group_augmentation_uses_best_eligible_id_for_each_stem():
    questions = [Question(id=i, content=content) for i, content in enumerate(["A", "B", "A", "C"], 1)]
    rows = [{"count": 1}] * 3
    # First choice 1 and third choice 3 are different metadata records for A.
    # Three slots can only be filled by placing B in the first row.
    groups = [{1, 2}, {3}, {2, 4}]
    selected, report = allocate_blueprint(rows, groups, questions, [True, "1", 999, 2, 3, 4])
    assert [q.id for q in selected] == [2, 3, 4]
    assert [r["ids"] for r in report] == [[2], [3], [4]]
    assert all(r["selected"] == r["requested"] and r["shortfall"] == 0 for r in report)
    selected, report = allocate_blueprint(rows, groups, questions, ["3", 3])
    assert [q.id for q in selected] == [3]
    assert [r["shortfall"] for r in report] == [1, 0, 1]


def test_best_ranked_ids_when_duplicates_have_different_eligibility():
    questions = [Question(id=i, content=content) for i, content in enumerate(["A", "A", "B", "C"], 1)]
    groups = [{1, 3}, {2, 3, 4}]
    selected, _ = allocate_blueprint([{"count": 1}] * 2, groups, questions, [2, 3, 4, 1])
    assert [q.id for q in selected] == [3, 2]


def test_assignment_cardinality_matches_exhaustive_small_pools():
    random = Random(20261121)
    for _ in range(100):
        questions = [Question(id=i, content=str(random.randrange(5))) for i in range(1, 7)]
        groups = [{q.id for q in questions if random.randrange(3)} for _ in range(3)]
        rows = [{"count": 1}] * 3
        selected, reports = allocate_blueprint(rows, groups, questions, [q.id for q in questions])
        best = 0
        full_costs = []
        # Include distinct empty slot tokens so all partial assignments are represented.
        for options in permutations([None, None, None, *questions], 3):
            real = [q for q in options if q is not None]
            if (len({q.content for q in real}) == len(real)
                    and all(q is None or q.id in ids for q, ids in zip(options, groups))):
                best = max(best, len(real))
                if len(real) == len(rows):
                    full_costs.append(sum(q.id for q in real))
        assert len(selected) == best
        if full_costs:
            assert sum(q.id for q in selected) == min(full_costs)
        for report, group in zip(reports, groups):
            assert set(report["ids"]) <= group


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as db:
            yield db
    finally:
        engine.dispose()


def _curriculum(query, book, chapter, knowledge):
    for column, value in ((Question.category_compulsory, book), (Question.category_chapter, chapter),
                          (Question.category_knowledge, knowledge)):
        if value:
            query = query.filter(column == value)
    return query


def test_group_queries_protect_older_narrow_scopes_and_check_all_memberships(session):
    rows = parse_blueprint([{"chapter": "同章", "count": 29},
                            {"compulsory": "B", "chapter": "同章", "knowledge": "S", "knowledge_point_code": "K",
                             "question_type": "custom", "difficulty": "easy_error", "count": 1}])
    session.add(KnowledgePoint(code="K", name="考点", original_name="考点", source="test"))
    for i in range(1, 205):
        session.add(Question(id=i, content=f"题目{i}", category_compulsory="B", category_chapter="同章",
                             category_knowledge="S", question_type="custom", difficulty="easy_error"))
    session.flush()
    for qid, role, status in ((1, "main", "suggested"), (2, "auxiliary", "confirmed"), (3, "main", "confirmed")):
        session.add(QuestionKnowledgePoint(question_id=qid, point_code="K", role=role, status=status))
    session.commit()
    query = session.query(Question).filter(Question.id != 3)
    candidates, memberships = collect_blueprint_candidates(query, rows, apply_curriculum=_curriculum,
                                                           excluded_ids=[204])
    ids = [q.id for q in candidates]
    assert len(set(ids)) == len(ids) == MAX_CANDIDATES
    assert 204 not in ids and 3 not in ids
    assert memberships == [set(ids), {1}]
    result, report = allocate_blueprint(rows, memberships, candidates, ids)
    assert len(result) == 30 and report[1]["ids"] == [1]


def test_group_retrieval_skips_existing_or_repeated_stems_before_limit(session):
    session.add_all([Question(id=i, content="同题" if i > 5 else f"保留{i}", difficulty="normal")
                     for i in range(1, 153)])
    session.commit()
    target = parse_blueprint([{"count": 5, "difficulty": "normal"}])
    excluded = {_content_key(Question(content="同题"))}
    for keys, expected in ((excluded, 5), (set(), 6)):
        candidates, groups = collect_blueprint_candidates(session.query(Question), target,
            apply_curriculum=_curriculum, excluded_keys=keys)
        assert len(candidates) == expected
        assert {1, 2, 3, 4, 5} <= groups[0]
        assert len({_content_key(q) for q in candidates}) == expected

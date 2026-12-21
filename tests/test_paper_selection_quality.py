"""Read-only retrieval, teaching signals and coverage on an isolated SQLite library."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from mathbank.database import Base, KnowledgePoint, Question, QuestionKnowledgePoint
from mathbank.paper_selection import (
    MAX_CANDIDATES, apply_selection_exclusions, candidate_quality_signals, collect_candidates,
    excluded_content_keys, parse_selection_request, select_local_candidates,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_strong_topic_reaches_pool_despite_a_newer_batch_of_incidental_mentions(db):
    primary = Question(content="已知映射，研究其对应关系。")
    section = Question(content="研究如下对应关系。", category_knowledge="函数的概念")
    point = KnowledgePoint(code="FUN", name="函数的定义", original_name="函数的定义", source="test")
    db.add_all([primary, section, point])
    db.flush()
    db.add(QuestionKnowledgePoint(question_id=primary.id, point_code=point.code, role="main"))
    db.add_all(Question(content=f"数列问题{n}，也可用函数表示", answer_markdown="有解答")
               for n in range(2 * MAX_CANDIDATES))
    db.commit()
    pool = collect_candidates(db.query(Question), topics=["函数"])
    assert len(pool) == MAX_CANDIDATES
    assert {q.id for q in select_local_candidates(pool, 2, topics=["函数"])} == {primary.id, section.id}
    assert candidate_quality_signals(primary, ["函数"])["topic_evidence"] == ["主考点命中“函数”"]
    assert candidate_quality_signals(section, ["函数"])["topic_evidence"] == ["教材小节命中“函数”"]


def test_small_requested_theme_survives_other_direct_matches_and_multiple_tags(db):
    rare = Question(content="在复平面中求点的模。", category_knowledge="复数的模")
    db.add(rare)
    db.add_all(Question(content=f"集合例{index}", category_knowledge="集合概念")
               for index in range(220))
    db.commit()
    topics = ["集合", "复数"]
    pool = collect_candidates(db.query(Question), topics=topics)
    assert rare.id in {q.id for q in pool}
    chosen = select_local_candidates(pool, 2, topics=topics)
    assert {q.category_knowledge for q in chosen} == {"复数的模", "集合概念"}


def test_local_ranking_prefers_available_material_and_varies_numeric_templates(db):
    teacher = Question(content="说明定义域如何影响结论。", answer_markdown="逐项讨论。", review="适合比较边界。", source="校本讲义")
    bare = Question(content="说明另一个命题。", source="未知", answer_markdown="待补充")
    varied = Question(content="请构造一个反例。", answer_markdown="构造如下。")
    db.add_all([teacher, bare, varied])
    db.add_all(Question(content=f"已知 a={n}，计算 a+1。", answer_markdown="代入计算。") for n in range(250))
    db.commit()
    pool = collect_candidates(db.query(Question))
    chosen = select_local_candidates(pool, 3)
    assert {q.id for q in chosen} >= {teacher.id, varied.id}
    assert len({q.content for q in chosen}) == 3
    assert candidate_quality_signals(teacher)["signals"] == ["有答案或解析", "有教师评析", "有来源标注"]
    assert candidate_quality_signals(bare)["signals"] == []


def test_cart_content_keys_exclude_copied_question_but_keep_distinct_figures(db):
    original = Question(content="<!-- MathBank source attribution:\n旧卷\n-->\n\n求 面积")
    original.image_paths = ["a.png"]
    copy = Question(content="求面积")
    copy.image_paths = ["a.png"]
    other = Question(content="求面积")
    other.image_paths = ["b.png"]
    diagram = Question(content=" \t")
    diagram.image_paths = ["c.png"]
    tikz = Question(content="", tikz_code="\\draw (0,0)--(1,1);")
    db.add_all([original, copy, other, diagram, tikz,
                Question(content="\t\n 　"), Question(content="<!-- MathBank source attribution:\n来源\n-->\n\n")])
    db.commit()
    keys = excluded_content_keys(db, [original.id])
    remaining = collect_candidates(db.query(Question), excluded_ids=[original.id], excluded_keys=keys)
    assert {q.id for q in remaining} == {other.id, diagram.id, tikz.id}


@pytest.mark.parametrize("prompt,scope", [
    ("优先旧题", ""), ("高三复习", ""), ("只要未用过的题", "unused"), ("仅限从未用过的题", "unused"),
    ("排除已用过的题", "unused"), ("不要用旧题", "unused"), ("只选用过的题", "used"),
])
def test_only_explicit_use_requirements_impose_usage_filter(prompt, scope):
    parsed = parse_selection_request({"prompt": prompt})
    assert parsed["usage_scope"] == scope


def test_strict_exclusions_apply_to_all_candidates(db):
    good = Question(content="研究函数图像。", usage_count=0)
    comment = Question(content="<!-- MathBank source attribution:\n导数讲义\n-->\n\n函数图像的定义域。", usage_count=0)
    image = Question(content="函数题 ![坐标图](/static/uploads/导数.png)", usage_count=0)
    used = Question(content="另一个函数题。", usage_count=2)
    mixed = Question(content="画出函数的图像。", category_chapter="函数与导数", category_knowledge="函数的概念")
    db.add_all([good, comment, image, used, mixed, Question(content="函数的导数如何计算？"),
                Question(content="函数题。", category_knowledge="导数概念")])
    db.commit()
    request = parse_selection_request({"prompt": "函数专题，不考导数，只要未用过的题"})
    assert request["excluded_topics"] == ["导数"] and request["topics"] == ["函数"]
    query = apply_selection_exclusions(db.query(Question), request)
    assert {q.id for q in collect_candidates(query, topics=request["topics"])} == {good.id, comment.id, image.id, mixed.id}
    assert apply_selection_exclusions(db.query(Question), {"usage_scope": "used"}).one().id == used.id
    assert select_local_candidates([good, used], 1, review=True)[0].id == used.id
    assert select_local_candidates([good, used], 1, review=False)[0].id == good.id


def test_group_counts_do_not_infer_additional_quotas_from_teachers_notes():
    request = parse_selection_request({"prompt": "选2道单选、3道填空，共50道，不考导数", "limit": 5},
                                      infer_counts=False)
    assert request["limit"] == 5 and request["type_counts"] == {}
    assert request["excluded_topics"] == ["导数"]


def test_same_stem_different_type_imports_leave_the_only_feasible_slot_recoverable(db):
    only_fill = Question(content="求面积。", question_type="fill_in_blank")
    other_choice = Question(content="另选一个命题。", question_type="single_choice")
    copied_choice = Question(content="求面积。", question_type="single_choice", answer_markdown="有答案")
    db.add_all([only_fill, other_choice, copied_choice])
    db.commit()
    counts = {"single_choice": 1, "fill_in_blank": 1}
    candidates = collect_candidates(db.query(Question), type_counts=counts)
    assert {q.id for q in candidates} == {only_fill.id, other_choice.id, copied_choice.id}
    assert {q.id for q in select_local_candidates(candidates, 2, type_counts=counts)} == {other_choice.id, only_fill.id}


def _topic_request(db, text):
    from mathbank.paper_topic_intent import refine_catalog_topics
    req = parse_selection_request({"prompt": text})
    refine_catalog_topics(db, text, req)
    return req


def _point(db, code, name, aliases=()):
    point = KnowledgePoint(code=code, name=name, original_name=name, source="test")
    point.aliases = list(aliases)
    db.add(point)
    return point


def _tag(db, question, point):
    db.flush()
    db.add(QuestionKnowledgePoint(question_id=question.id, point_code=point.code, role="main"))


def test_compound_goal_does_not_promote_generic_or_neighboring_functions(db):
    generic = _point(db, "GEN", "判断或证明函数的单调性", ["函数的单调性"])
    exponential = _point(db, "EXP", "指数函数的单调性与最值")
    comparison = _point(db, "SIZE", "利用指数函数的图象与性质比较大小")
    wrong = _point(db, "LOG", "利用对数函数的图象与性质比较大小")
    records = [Question(content=label) for label in ("甲题", "乙题", "丙题", "丁题")]
    db.add_all(records)
    for q, k in zip(records, (generic, exponential, comparison, wrong)):
        _tag(db, q, k)
    db.commit()
    req = _topic_request(db, "考查指数函数的单调性，判断增减或比较大小。")
    assert [str(t) for t in req["topics"]] == ["指数函数的单调性", "指数函数的比较大小"]
    pool = collect_candidates(db.query(Question), topics=req["topics"])
    assert {q.id for q in pool} == {records[1].id, records[2].id}


def test_real_catalog_alias_and_point_family_are_both_usable_with_local_points(db):
    family = _point(db, "CHEM", "利用诱导公式化简")
    same = _point(db, "CUSTOM", "本班的归纳练习", ["诱导公式"])
    _point(db, "MISMATCH", "集合元素的关系")
    db.commit()
    req = _topic_request(db, "集合与诱导公式")
    topics = req["topics"]
    assert [str(x) for x in topics] == ["集合", "诱导公式"]
    assert set(topics[1].codes) == {family.code, same.code}
    assert set(topics[1].preferred_codes) == {same.code}
    req = _topic_request(db, "本班的归纳练习")
    assert req["topics"][0].codes == ("CUSTOM",)


def test_curriculum_negations_and_independent_topics_survive_mixed_broad_fine_lists(db):
    p = _topic_request(db, "函数奇偶性。尚未学指数函数、对数函数和三角函数。")
    assert [str(t) for t in p["topics"]] == ["函数的奇偶性"]
    assert {str(t) for t in p["excluded_topics"]} == {"指数函数", "对数函数", "三角函数"}
    p = _topic_request(db, "排除奇偶性，练习抽象函数的定义域，不用导数")
    assert [str(t) for t in p["topics"]] == ["抽象函数的定义域"]
    assert {str(t) for t in p["excluded_topics"]} == {"奇偶性", "导数"}


def test_practice_focus_uses_primary_targets_question_clause_and_independent_choice_blocks(db):
    target = _point(db, "EXP", "指数函数的单调性")
    other = _point(db, "OTHER", "不等式的性质")
    ask = Question(content=r"下列指数函数中单调递增的是（ ）\begin{choices}\item 甲\item 乙\end{choices}")
    incidental = Question(content="已知某指数函数单调递增，求参数的范围。")
    mixed = Question(content=r"下列指数函数何者单调递增？\begin{choices}\item 甲\item 乙\end{choices}")
    bundled = Question(content=ask.content + "\n\n" + ask.content)
    db.add_all([ask, incidental, mixed, bundled])
    for q in (ask, incidental, mixed, bundled):
        _tag(db, q, target)
    _tag(db, mixed, other)
    db.commit()
    req = _topic_request(db, "考查指数函数的单调性，判断增减或比较大小。")
    result = select_local_candidates([bundled, mixed, ask, incidental], 2, topics=req["topics"])
    assert result[0].id == ask.id and bundled not in result
    assert "设问要求判断增减" in candidate_quality_signals(ask, req["topics"])["signals"]
    assert "设问要求判断增减" not in candidate_quality_signals(incidental, req["topics"])["signals"]


def test_material_identity_merges_only_unambiguous_math_presentation():
    from mathbank.paper_selection import _content_key
    def key(text):
        return _content_key(Question(content=text))
    assert key(r'满足“\(f(x)=2^{x}\)”的函数') == key(r'满足 \(f(x)=2^x\) 的函数')
    for left, right in [
        (r"$a^{12}$", r"$a^12$"), (r"$a^{x}$", r"$a^{y}$"),
        (r"$[1,2)$", r"$(1,2)$"), (r"$f'(x)$", r"$f(x)$"),
        (r"$\sin x$", r"$\sinx$"), (r"`$a^{x}$`", r"`$a^x$`"),
        (r"$\text{a^{x}}$", r"$\text{a^x}$"),
        (r"![图](g^{x}.png)", r"![图](g^x.png)"),
        (r"\begin{choices}\item $1$\item $2$\end{choices}", r"\begin{choices}\item $2$\item $1$\end{choices}"),
    ]:
        assert key(left) != key(right), (left, right)


def test_topic_focused_main_points_outrank_exact_alias_on_mixed_items(db):
    alias = _point(db, "ALIAS", "指数函数单调性的判断", ["指数函数的单调性"])
    group = _point(db, "COMPARE", "利用指数函数的图象与性质比较大小")
    other = _point(db, "TRIG", "掌握余弦函数的性质")
    pure = Question(content="比较三个正数的大小。")
    mixed = Question(content="下列函数中单调递增的是（ ）")
    db.add_all([pure, mixed])
    for q, k in [(pure, group), (mixed, alias), (mixed, other)]:
        _tag(db, q, k)
    db.commit()
    topics = _topic_request(db, "练习指数函数的单调性，判断增减或比较大小。")["topics"]
    assert select_local_candidates([mixed, pure], 1, topics=topics) == [pure]

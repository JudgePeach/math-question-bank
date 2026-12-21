"""Synthetic paper variants. Never access a user's bank, images or provider."""
import json
from types import SimpleNamespace

import pytest

from mathbank import paper_selection_api as api
from mathbank.database import KnowledgePoint, Question, QuestionKnowledgePoint
from mathbank.paper_selection import MAX_CANDIDATES
from mathbank.question_duplicate_service import upsert_question_fingerprint
from mathbank.question_duplicates import build_question_fingerprint
from test_paper_blueprint_api import validate_choice
from test_paper_selection_api import no_real_selection_requests  # noqa: F401


def variants(client, seed, **options):
    import main
    return client.post("/api/paper/variants", json={"question_id": seed, **options},
                       headers={"X-Local-Token": main.LOCAL_TOKEN})


def add(db, content, main="", aux="", **kwargs):
    q = Question(content=content, **kwargs)
    db.add(q)
    db.flush()
    for name, role in ((main, "main"), (aux, "auxiliary")):
        if name:
            if not db.get(KnowledgePoint, name):
                db.add(KnowledgePoint(code=name, name=name, original_name=name, source="test"))
                db.flush()
            db.add(QuestionKnowledgePoint(question_id=q.id, point_code=name, role=role))
    db.commit()
    return q.id


def reasons(result):
    return {item["id"]: {reason["kind"]: reason for reason in item["variant_match"]["reasons"]}
            for item in result["data"]}


def test_reasons_need_both_questions_and_a_specific_link(client, db_session, monkeypatch):
    def forbid(*a):
        pytest.fail("local matching must not even resolve model credentials")
    monkeypatch.setattr(api, "resolve_text_provider", forbid)
    point = "三角函数的最值"
    seed = add(db_session, r"求 $3\sin x+4\cos x$ 的最大值。", point,
               answer_markdown="利用辅助角公式，合成为一个正弦项。",
               review="注意由角所在的象限确定符号。", difficulty="easy_error", association_group_id="G")
    method = add(db_session, "海面潮高的模型中，求最高水位。", point,
                 answer_markdown="用合一变形得到振幅。")
    risk = add(db_session, "已知角是第二象限角，求半角的正切。", point,
               review="易错点是忽略半角所在象限。")
    linked = add(db_session, "教材已经关联的题目", association_group_id="G")
    for bad in ("并未使用辅助角公式，而是求导。", "若改为求最值，可以使用辅助角公式。",
                "本题无需辅助角公式。", "仅作演示：\x60辅助角公式\x60", "![辅助角公式](/static/uploads/x.png)",
                "用导数比较端点值。", "已求出角所在的象限。"):
        add(db_session, "判定函数的奇偶性。" + str(len(bad)), point, answer_markdown=bad,
            difficulty="easy_error", tags="辅助角公式，易错，象限")
    result = variants(client, seed).json()
    assert result["seed"]["id"] == seed
    evidence = reasons(result)
    assert list(evidence)[0] == linked
    assert set(evidence) == {linked, method, risk}
    assert "库内已关联" == evidence[linked]["linked"]["label"]
    assert evidence[method]["method"]["label"] == "辅助角公式"
    assert evidence[method]["method"]["seed"]["quote"] in result["seed"]["answer_markdown"]
    assert "合一变形" in evidence[method]["method"]["candidate"]["quote"]
    assert evidence[risk]["pitfall"]["label"] == "象限与符号"
    assert evidence[risk]["pitfall"]["seed"]["field"] == "review"
    assert db_session.get(Question, method).association_group_id == ""
    assert all(q["usage_count"] == 0 for q in result["data"])


def test_coarse_topic_alone_does_not_admit_same_level_or_different_tasks(client, db_session):
    seed = add(db_session, r"已知函数 $f(x)=\log_2(x-1)$，求函数的定义域。", "对数函数",
               answer_markdown="直接求解。", review="注意真数必须为正。", difficulty="easy_error")
    for content in (r"已知函数 $f(x)=\log_2(x-1)$，求函数的值域。",
                    "研究对数函数的单调性。", "定义域为实数集的二次函数有几个零点？"):
        add(db_session, content, "对数函数", difficulty="easy_error", review="注意区间端点。")
    result = variants(client, seed).json()
    assert result["data"] == [] and result["review_count"] == 3


def test_variants_preserve_filters_and_remove_cart_and_seed_copies(client, db_session):
    base = dict(category_compulsory="必修一", category_chapter="集合", category_knowledge="子集",
                source="本学期", difficulty="easy_error", main="子集", question_type="fill_in_blank")
    seed = add(db_session, "已知集合，求子集的个数。", review="易忽略空集的情形。", **base)
    add(db_session, "已知集合，求子集的个数。", review="注意空集。", **base)
    target = add(db_session, "判断包含关系对参数的限制。", review="注意不要漏掉空集。", **base)
    old = add(db_session, "求集合的参数范围。", review="注意空集情形。", **base)
    add(db_session, "求集合的参数范围。", review="易遗漏空集。", **base)
    for field, value in [("source", "本学期旧卷"), ("source", "其他"), ("category_knowledge", "并集"),
                         ("category_compulsory", "必修二"), ("question_type", "single_choice"),
                         ("difficulty", "hard"), ("main", "集合表述")]:
        add(db_session, "给出限制" + value, review="注意空集。", **{**base, field: value})
    result = variants(client, seed, compulsory="必修一", chapter="集合", knowledge="子集",
                      difficulty="easy_error", question_type="fill_in_blank", keyword="本学期",
                      search_rules=[dict(field="source", operator="exclude", keyword="旧卷")],
                      knowledge_point_codes=["子集"], exclude_ids=[old, seed]).json()
    assert list(reasons(result)) == [target]
    assert validate_choice(client, result["seed"], *result["data"]).status_code == 200
    db_session.get(Question, seed).review = "教师已改写原题评析。"
    db_session.commit()
    assert validate_choice(client, result["seed"], *result["data"]).status_code == 409


def test_numeric_variants_use_existing_index_even_without_topic_or_nearby_ids(client, db_session):
    content = r"已知数列 $\{a_n\}$ 的首项为 $2$，公差是 $5$，求该等差数列的前 $30$ 项和。"
    seed = add(db_session, content)
    db_session.add_all(Question(content=f"其他题 {i}") for i in range(MAX_CANDIDATES + 50))
    db_session.commit()
    target = add(db_session, content.replace("30", "40"))
    for qid in (seed, target):
        q = db_session.get(Question, qid)
        upsert_question_fingerprint(db_session, q, build_question_fingerprint({"content": q.content}))
    db_session.commit()
    result = variants(client, seed).json()
    assert list(reasons(result)) == [target]
    assert "structure" in reasons(result)[target]
    assert result["candidate_count"] <= MAX_CANDIDATES


def test_rare_method_beats_recent_distractors_and_results_stay_bounded(client, db_session):
    seed = add(db_session, "求数列的前 n 项和。", category_knowledge="数列求和", answer_markdown="用错位相减法求和。")
    rare = add(db_session, "求某项加权总额。", category_knowledge="数列求和", answer_markdown="先错位相减再整理等式。")
    db_session.add_all(Question(content=f"计算第 {i} 项。", category_knowledge="数列求和",
                                 answer_markdown="只需裂项相消。") for i in range(MAX_CANDIDATES * 3))
    db_session.commit()
    result = variants(client, seed).json()
    assert result["candidate_count"] == MAX_CANDIDATES and list(reasons(result)) == [rare]


def test_main_and_auxiliary_together_are_a_label_not_a_verified_method(client, db_session):
    seed = add(db_session, "求最大利润。", "最值", "基本不等式")
    similar = add(db_session, "如何选址使距离和最短？", "最值", "基本不等式")
    add(db_session, "说明成立的范围。", "其他", "基本不等式")
    result = variants(client, seed).json()
    assert list(reasons(result)) == [similar] and set(reasons(result)[similar]) == {"points"}


@pytest.mark.parametrize("value", [False, None, "2", 1.5, 0, 2**63])
def test_bad_seed_is_never_coerced(client, value):
    assert variants(client, value).status_code == 400


def test_missing_seed_or_invalid_scope(client, db_session):
    assert variants(client, 99999).status_code == 404
    seed = add(db_session, "合成原题")
    for options in ({"exclude_ids": [False]}, {"ai_review": 1}, {"difficulty": []}, {"search_rules": {}},
                    {"knowledge_point_mode": "other"}):
        assert variants(client, seed, **options).status_code == 400
    assert variants(client, seed, expected_version_code="stale").status_code == 409
    assert variants(client, seed, ai_review=True, seed_revision="stale").status_code == 409


def mock_review(monkeypatch, rows, finish="stop", on_send=None):
    monkeypatch.setattr(api, "resolve_text_provider", lambda _: SimpleNamespace(
        api_key="fake", api_base="https://example.invalid", model_name="test", provider_label="mock",
        provider_code="test", reasoning_effort=None))
    sent = []

    def respond(provider, payload, **kwargs):
        sent.append((json.loads(payload["messages"][1]["content"]), kwargs))
        if on_send:
            on_send()
        return SimpleNamespace(json=lambda: {"choices": [{"finish_reason": finish,
            "message": {"content": json.dumps({"matches": rows})}}]})
    monkeypatch.setattr(api, "post_chat_completion", respond)
    return sent


def review_pair(client, db):
    original = "先把分式拆成两项，求和时中间的项全部抵消。"
    solution = "把相邻两个分母的倒数作差，再逐项抵消。"
    seed = add(db, "求一个分式数列的和。", "数列求和", answer_markdown=original, source="不发送来源")
    target = add(db, "求某个乘积的倒数之和。", "数列求和", answer_markdown=solution)
    row = dict(id=target, kind="method", label="分式拆项后相邻抵消", change="分母的公差发生变化",
               seed=dict(field="answer_markdown", quote=original), candidate=dict(field="answer_markdown", quote=solution))
    response = variants(client, seed).json()
    assert response["data"] == []
    return seed, row, dict(ai_review=True, seed_revision=response["seed"]["selection_revision"])


def test_model_uses_one_batch_and_exact_paired_quotes_only(client, db_session, monkeypatch):
    seed, row, options = review_pair(client, db_session)
    for i in range(20):
        add(db_session, f"无关任务{i}", "数列求和")
    calls = mock_review(monkeypatch, [{**row, "id": 12345678}, {**row, "id": True}, row, row])
    result = variants(client, seed, **options).json()
    assert len(calls) == 1 and len(calls[0][0]["candidates"]) == 8
    assert "不发送来源" not in str(calls)
    assert calls[0][1]["retry_connection"] is False
    assert result["ai_review"] and list(reasons(result)) == [row["id"]]
    assert reasons(result)[row["id"]]["method"]["change"] == row["change"]


@pytest.mark.parametrize("mode", ["length", "fake", "reversed", "pitfall", "missing"])
def test_bad_review_fails_closed_without_an_automatic_retry(client, db_session, monkeypatch, mode):
    seed, row, options = review_pair(client, db_session)
    if mode == "fake":
        row["seed"]["quote"] = "这是模型虚构的原题依据。"
    if mode == "reversed":
        row["seed"], row["candidate"] = row["candidate"], row["seed"]
    if mode == "pitfall":
        row["kind"] = "pitfall"
    if mode == "missing":
        row["id"] = 100000
    calls = mock_review(monkeypatch, [row], "length" if mode == "length" else "stop")
    assert variants(client, seed, **options).status_code == 502
    assert len(calls) == 1


def test_no_images_or_credentials_never_triggers_an_unsupported_request(client, db_session, monkeypatch):
    seed, row, options = review_pair(client, db_session)
    assert variants(client, seed, **options).status_code == 400
    calls = mock_review(monkeypatch, [row])
    q = db_session.get(Question, row["id"])
    q.content += "如图所示。"
    db_session.commit()
    assert variants(client, seed, **options).status_code == 400
    assert not calls


def test_model_wait_releases_snapshot_and_changed_records_are_rejected(client, db_session, monkeypatch):
    seed, row, options = review_pair(client, db_session)
    def edit():
        assert not db_session.in_transaction()
        db_session.get(Question, row["id"]).answer_markdown = "已修改"
        db_session.commit()
    calls = mock_review(monkeypatch, [row], on_send=edit)
    assert variants(client, seed, **options).status_code == 409
    assert len(calls) == 1


def test_method_reaches_across_chapters_through_actual_catalog_names(client, db_session):
    seed = add(db_session, "按每年递增的金额投入，求投资总额。", "数列的实际应用",
               category_chapter="数学建模", answer_markdown="将总额写为数列和，用错位相减法求和。")
    target = add(db_session, r"求 $\sum_{k=1}^n k2^k$。", "错位相减法求和",
                 category_chapter="数列", answer_markdown="两边乘以 2，再错位相减。")
    add(db_session, "如何计算另外一个和？", "错位相减法求和", category_chapter="数列",
        answer_markdown="不适合直接套用错位相减法。")
    add(db_session, "给出通项", "错位相减法求和", category_chapter="数列",
        review="若使用错位相减法，原条件还需要调整。")
    result = variants(client, seed).json()
    assert list(reasons(result)) == [target]
    assert reasons(result)[target]["method"]["label"] == "错位相减"
    assert not variants(client, seed, chapter="数学建模").json()["data"]


def test_boilerplate_and_conflicting_operations_are_not_structural_matches(client, db_session):
    seed = add(db_session, "如图，求阴影部分的面积。![](/static/uploads/d1.png)")
    add(db_session, "如图，求阴影部分的面积。![](/static/uploads/d2.png)")
    assert not variants(client, seed).json()["data"]
    q = r"已知集合 $A=\{1,2,3,4\}$，$B=\{3,4,5,6\}$，求 $A\cap B$。"
    seed = add(db_session, q)
    add(db_session, q.replace(r"\cap", r"\cup"))
    assert not variants(client, seed).json()["data"]


def test_confirming_ai_review_checks_original_image_and_never_accepts_client_paths(
        client, db_session, monkeypatch, tmp_path):
    from PIL import Image
    import main
    import mathbank.paper_selection_ai as reading

    monkeypatch.setattr(reading, "UPLOADS_DIR", tmp_path)
    path = tmp_path / "triangle.png"
    Image.new("RGB", (36, 32), "white").save(path)
    seed, row, _ = review_pair(client, db_session)
    q = db_session.get(Question, seed)
    q.content += "![](/static/uploads/triangle.png)"
    db_session.commit()
    response = variants(client, seed).json()
    monkeypatch.setattr(api, "resolve_text_provider", lambda _: SimpleNamespace(
        api_key="fake", api_base="https://example.invalid", model_name="deepseek-flash", provider_label="mock",
        provider_code="deepseek", reasoning_effort=None))
    calls = []

    def respond(provider, payload, **kwargs):
        calls.append(payload)
        return SimpleNamespace(json=lambda: {"choices": [{"finish_reason": "stop",
            "message": {"content": json.dumps({"matches": [row]})}}]})
    monkeypatch.setattr(api, "post_chat_completion", respond)
    result = variants(client, seed, ai_review=True, seed_revision=response["seed"]["selection_revision"]).json()
    assert len(calls) == 1 and calls[0]["messages"][1]["content"][-1]["type"] == "image_url"
    selected = [dict(id=it["id"], revision=it["selection_revision"]) for it in (result["seed"], result["data"][0])]

    def check():
        return client.post("/api/paper/check-selection", json=dict(items=selected),
                           headers={"X-Local-Token": main.LOCAL_TOKEN})
    selected[0]["image_hashes"] = [str(path)]
    assert check().status_code == 400
    selected[0]["image_hashes"] = result["seed"]["selection_image_hashes"]
    assert check().status_code == 200
    Image.new("RGB", (36, 32), "black").save(path)
    assert check().status_code == 409


def test_excerpt_never_cuts_a_fraction_in_half():
    from mathbank.paper_variant_evidence import profile
    from mathbank.word_math import iter_word_math_spans

    equation = r"$\dfrac{\sqrt{3}\cos x-\sin x}{2}$"
    for padding in (0, 15):
        text = "使用辅助角公式可将函数化成一项，" + equation + "，再令 " + equation + " 为新的变量" * padding
        q = Question(content="求函数的值域", answer_markdown=text)
        quote = profile(q).methods["辅助角公式"]["quote"]
        assert quote in text and equation in quote and not any(s.issue for s in iter_word_math_spans(quote))

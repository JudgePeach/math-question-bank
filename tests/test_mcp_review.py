"""Disposable bank and real desktop review endpoints for MCP cart shares and corrections."""
from __future__ import annotations

import hashlib
import json
import sqlite3

import pytest

from mathbank import mcp_review_api as api, mcp_workspace as ws
from mathbank.database import Question, QuestionFingerprint, DocumentImportReceipt
from test_mcp_formal_import import formal  # noqa: F401
from test_mcp_tools import call, ok, library, update  # noqa: F401


URL = "/api/settings/assistant/corrections"
CART = "/api/settings/assistant/cart"


@pytest.fixture
def bank(formal):
    env = formal
    key = env.submit(env.q, env.other)
    assert env.post(key, env.post(key)["preview_token"])["created_count"] == 2
    env.backups.clear()
    env.exports.clear()
    env.detail = lambda: ok(env.library, "get_questions", seq_nums=[1, 2])["items"]
    return env


def fix(item, **changes):
    return dict(id=item["id"], revision_sha256=item["revision_sha256"], changes=changes,
                reason="逐步验算，补充明确的推导。")


def proposal(bank):
    q1, q2 = bank.detail()
    return {"title": "函数校订", "items": [
        fix(q1, answer_markdown="共有 $2^2=4$ 个子集。", review="建议树形图验证。"),
        fix(q2, content="求函数 $f(x)=x^2-2x$ 在实数集上的最小值。",
            answer_markdown=r"$f(x)=(x-1)^2-1\ge -1$，故最小值为 $-1$。", tags="配方法")]}


def review(bank, key):
    result = bank.client.post(URL, json={"action": "review", "proposal_id": key})
    assert result.status_code == 200, result.text
    assert result.headers["Cache-Control"] == "no-store"
    return result.json()


def choose(bank, state, action="apply", numbers=(1,), expected=200, **extra):
    args = dict(action=action, proposal_id=state["proposal_id"], review_token=state["review_token"],
                confirmed=True, numbers=list(numbers))
    result = bank.client.post(URL, json={**args, **extra})
    assert result.status_code == expected, result.text
    assert str(bank.root) not in result.text
    return result.json()


def test_review_partial_commit_replay_undo_and_real_receipts(bank):
    before = bank.detail()
    args = proposal(bank)
    result = ok(bank.library, "propose_corrections", **args)
    key = result["proposal_id"]
    assert bank.detail() == before and not bank.backups and not bank.exports
    assert result["counts"] == {"pending": 2} and "review_token" not in result
    assert len(ws.records("corrections")) == 1
    assert ok(bank.library, "propose_corrections", **args) == result
    checked = review(bank, key)
    assert checked["items"][0]["before"] == {"answer_markdown": before[0]["answer_markdown"], "review": ""}
    assert checked["items"][1]["after"] == args["items"][1]["changes"]
    assert choose(bank, checked)["numbers"] == [1]
    after = bank.detail()
    assert after[1] == before[1] and after[0]["review"] == "建议树形图验证。"
    assert after[0]["answer_markdown"] == args["items"][0]["changes"]["answer_markdown"]
    assert after[0]["knowledge_points"] == before[0]["knowledge_points"]
    assert bank.backups == ["backup"] and bank.exports == ["mcp_correction_apply"]
    choose(bank, checked, expected=409)
    assert ok(bank.library, "propose_corrections", **args)["counts"] == {"applied": 1, "pending": 1}
    assert len(bank.backups) == 1
    choose(bank, review(bank, key), numbers=(2,))
    assert bank.detail()[1]["tags"] == "配方法"
    state = review(bank, key)
    assert state["counts"] == {"applied": 2}
    choose(bank, state, action="undo", numbers=(1, 2))
    assert bank.detail() == before
    assert ok(bank.library, "get_correction_status", proposal_id=key)["counts"] == {"reverted": 2}
    assert len(bank.backups) == 3 and len(bank.exports) == 3
    with bank.sessions() as db:
        assert db.query(QuestionFingerprint).count() == 2
        assert db.query(DocumentImportReceipt).filter_by(project_id="mce:" + key).count() == 4
    choose(bank, state, action="undo", numbers=(1, 2), expected=409)
    choose(bank, review(bank, key), expected=409)


@pytest.mark.parametrize("header", [
    {"Origin": "https://invalid.example"}, {"X-Local-Token": "invalid"},
    {"X-MathBank-Launch-ID": "0"*32}, {"Sec-Fetch-Site": "cross-site"}, {"Forwarded": "by=test"},
])
def test_local_origin_and_instance_mandatory(bank, header):
    for path in (URL, CART):
        assert bank.client.post(path, headers=header, json={"action": "list"}).status_code == 403
    assert not bank.backups


def test_requires_review_selection_and_explicit_confirmation(bank):
    key = ok(bank.library, "propose_corrections", **proposal(bank))["proposal_id"]
    state = review(bank, key)
    choose(bank, state, expected=409, confirmed=False)
    choose(bank, state, expected=409, review_token="f"*64)
    choose(bank, state, expected=422, numbers=[])
    choose(bank, state, expected=409, numbers=[1, 1])
    choose(bank, state, expected=409, numbers=[3])
    choose(bank, state, expected=422, changes={"source": "unreviewed"})
    choose(bank, state, expected=409, action="undo")
    assert not bank.backups and not bank.exports
    for tool in ("apply_corrections", "undo_corrections", "commit_corrections"):
        assert call(bank.library, tool, proposal_id=key)["isError"]


def test_stale_changed_deleted_and_bank_use(bank):
    first, second = bank.detail()
    key = ok(bank.library, "propose_corrections", **proposal(bank))["proposal_id"]
    state = review(bank, key)
    with bank.sessions() as db:
        q = db.get(Question, second["id"])
        q.content = "在其他窗口更新的题目"
        db.commit()
    choose(bank, state, numbers=(1, 2), expected=409)
    assert not bank.backups and bank.detail()[0] == first
    assert review(bank, key)["counts"] == {"pending": 1, "conflict": 1}
    choose(bank, review(bank, key))
    with bank.sessions() as db:
        q = db.get(Question, first["id"])
        q.usage_count += 1
        db.commit()
    assert review(bank, key)["counts"]["applied"] == 1
    with bank.sessions() as db:
        db.get(Question, first["id"]).review = "后来校正"
        db.delete(db.get(Question, second["id"]))
        db.commit()
    latest = review(bank, key)
    assert latest["counts"] == {"conflict": 1, "deleted": 1}
    choose(bank, latest, action="undo", expected=409)
    assert bank.detail()[0]["review"] == "后来校正"


@pytest.mark.parametrize("cause", ["backup", "second_write", "fingerprint", "tamper"])
def test_no_partial_commit(bank, monkeypatch, cause):
    before = bank.detail()
    key = ok(bank.library, "propose_corrections", **proposal(bank))["proposal_id"]
    state = review(bank, key)
    def fail(*_, **__):
        raise RuntimeError("private diagnostics")

    if cause == "backup":
        monkeypatch.setattr(bank.service, "backup", fail)
    elif cause == "fingerprint":
        monkeypatch.setattr(api, "upsert_question_fingerprint", fail)
    elif cause == "second_write":
        old = api._prepare
        def second(db, entry, *args):
            old(db, entry, *args)
            if entry["id"] == before[1]["id"]:
                fail()
        monkeypatch.setattr(api, "_prepare", second)
    else:
        path = ws.folder("corrections", key) / "record.json"
        data = json.loads(path.read_bytes())
        data["proposal"]["items"][0]["after"]["review"] = "未经确认"
        path.write_bytes(ws.encode(data))
    result = choose(bank, state, numbers=(1, 2), expected=409 if cause in ("tamper","backup") else 503)
    assert "private" not in str(result) and not bank.exports
    assert bank.detail() == before
    with bank.sessions() as db:
        assert db.query(DocumentImportReceipt).filter_by(project_id="mce:" + key).count() == 0


@pytest.mark.parametrize("bad", [
    {"content": ""}, {"source": None}, {"question_type": "unknown"}, {"difficulty": "??"},
    {"content": "替换图片![](/static/uploads/x.png)"}, {"content": "图片[[图1]]"},
    {"answer_markdown": "![](https://example.org/p.png)"}, {"review": '<img src="private">'},
    {"question_type": "single_choice"}, {"question_type": "fill_in_blank"},
    {"image_paths": []}, {"tikz_code": "new"}, {"category_chapter": "换章"}, {"usage_count": 4},
])
def test_proposal_field_guards(bank, bad):
    row = fix(bank.detail()[0], **bad)
    assert call(bank.library, "propose_corrections", items=[row])["isError"]
    assert not ws.records("corrections") and not bank.backups


def test_reject_duplicates_and_enforce_original_revision(bank):
    q, other = bank.detail()
    row = fix(q, content=other["content"])
    for rows in ([], [row, row], [row]*21, [{**row, "revision_sha256": "1"*64}],
                 [{**row, "reason": ""}], [{**row, "changes": {}}], [fix(q, content=q["content"])]):
        assert call(bank.library, "propose_corrections", items=rows)["isError"]
    key = ok(bank.library, "propose_corrections", items=[row])["proposal_id"]
    expect = choose(bank, review(bank, key), expected=409)
    assert "重复" in expect["detail"] and bank.detail()[0] == q


def cart_input(bank):
    first, second = bank.detail()
    return {"title": "函数卷", "paper_type": "quiz", "items": [
        {"id": q["id"], "score": score, "content_sha256": q["content_sha256"],
         "question_type": q["question_type"], **extra}
        for q, score, extra in ((second, 0, dict(content_override=first["content"])), (first, 12, {}))]}


def test_cart_uses_actual_text_maintains_order_and_can_be_revoked(bank):
    original = bank.detail()
    payload = cart_input(bank)
    result = bank.client.post(CART, json={"action":"share","cart":payload})
    assert result.status_code == 200, result.text
    key = result.json()["id"]
    assert key in result.json()["prompt"] and "get_shared_cart" in result.json()["prompt"]
    page = ok(bank.library, "get_shared_cart", cart_id=key, page_size=1)
    assert page["total_score"] == 12 and page["total"] == 2 and page["next_page"] == 2
    assert page["summary"]["same_stem_positions"] == [[1,2]] and page["summary"]["overridden_positions"] == [1]
    q, = page["items"]
    assert q["score"] == 0 and q["id"] == original[1]["id"] and q["content"] == original[0]["content"]
    assert "answer_markdown" not in q and "review" not in q and "revision_sha256" not in q
    assert ok(bank.library, "get_shared_cart", cart_id=key, page=2, page_size=1)["items"][0]["id"] == original[0]["id"]
    assert bank.detail() == original and not bank.backups
    assert bank.client.post(CART, json={"action":"revoke","cart_id":key}).status_code == 200
    assert call(bank.library, "get_shared_cart", cart_id=key)["isError"]
    assert call(bank.library, "get_shared_cart")["isError"]


def test_original_change_and_incorrect_cart_material_fail_closed(bank):
    payload = cart_input(bank)
    key = bank.client.post(CART, json={"action":"share","cart":payload}).json()["id"]
    with bank.sessions() as db:
        db.get(Question, payload["items"][1]["id"]).content = "原题已改变"
        db.commit()
    assert call(bank.library, "get_shared_cart", cart_id=key, page_size=1)["isError"]
    assert bank.client.post(CART, json={"action":"share","cart":payload}).status_code == 409
    payload["items"][1]["id"] = payload["items"][0]["id"]
    assert bank.client.post(CART, json={"action":"share","cart":payload}).status_code == 409
    assert len(ws.records("carts")) == 1


def test_share_reads_200_in_one_snapshot_repeats_and_long_stems(library, tmp_path, monkeypatch):
    from functools import partial
    from mathbank.agent_reads import AgentReader
    from mathbank.mcp_cart import CartAction, cart_action

    monkeypatch.setattr(ws, "MCP_WORKSPACE_DIR", tmp_path / ".system_generated/assistant")
    db = sqlite3.connect(library[0])
    try:
        db.executemany("INSERT INTO questions(id,content,source) VALUES (?,?,?)",
                       [(n, "练习" + str(n), "自编") for n in range(100, 297)])
        db.commit()
    finally:
        db.close()
    reader = partial(AgentReader, library[0], uploads_dir=library[1])
    ids = [3] + list(range(100, 297)) + [12, 9]
    with reader() as client:
        ordered = [q for start in (0,100) for q in client.get_questions(
            ids=ids[start:start+100],profile="candidate")["items"]]
    items = [dict(id=q["id"], score=5, question_type=q["question_type"], content_sha256=q["content_sha256"])
             for q in ordered]
    long = "函数" * 25001
    items[1]["content_override"] = long
    args = CartAction.model_validate(dict(action="share", cart=dict(title="复核",paper_type="quiz",items=items)))
    initial = library[0].read_bytes()
    share = cart_action(args,reader_factory=reader)
    def read(**kw):
        return ok(library, "get_shared_cart", cart_id=share["id"], **kw)
    result = read()
    assert result["total_score"] == 1000 and result["total"] == 200
    assert result["summary"]["related_positions"] == [[1,200]]
    assert result["summary"]["difficulty_scores"] == {"normal":1000}
    assert result["summary"]["type_counts"] == {"detailed_answer":200}
    assert result["items"][1]["next_content_offset"] == 3600
    start, = read(page=2,page_size=1)["items"]
    end, = read(page=2,page_size=1,content_offset=start["next_content_offset"])["items"]
    assert start["content"] + end["content"] == long and end["next_content_offset"] is None
    assert read(page=20,page_size=10)["next_page"] is None
    assert read(page=20,page_size=10)["items"][-1]["id"] == 9
    assert initial == library[0].read_bytes()


def test_no_sharing_by_enumeration_expired_or_tampered_cart(bank, monkeypatch):
    from mathbank import mcp_cart
    from datetime import datetime, timezone, timedelta
    payload = cart_input(bank)
    key = bank.client.post(CART,json={"action":"share","cart":payload}).json()["id"]
    assert call(bank.library, "get_shared_cart", cart_id="../file")["isError"]
    assert call(bank.library, "get_shared_cart", cart_id=key, content_offset=1)["isError"]
    assert call(bank.library, "get_shared_cart", cart_id=key, page_size=11)["isError"]
    assert call(bank.library, "get_shared_cart", cart_id=key, page_size=1,content_offset=500000)["isError"]
    assert call(bank.library, "list_carts")["isError"]
    file = ws.folder("carts",key) / "record.json"
    original = file.read_bytes()
    data = json.loads(original)
    data["cart"]["items"][0]["score"] += 3
    file.write_bytes(ws.encode(data))
    assert call(bank.library, "get_shared_cart", cart_id=key)["isError"]
    file.write_bytes(original)
    class Later(datetime):
        @classmethod
        def now(cls, tz=timezone.utc):
            return datetime.now(tz)+timedelta(hours=25)
    monkeypatch.setattr(mcp_cart,"datetime",Later)
    assert call(bank.library, "get_shared_cart", cart_id=key)["isError"]
    listing = bank.client.post(CART,json={"action":"list"}).json()["items"][0]
    assert listing["expired"] and "prompt" not in listing


def test_paper_count_confirmation_and_removal_protection(bank):
    from mathbank.database import Paper, PaperQuestion
    key = ok(bank.library, "propose_corrections", **proposal(bank))["proposal_id"]
    old = review(bank, key)
    with bank.sessions() as db:
        paper = Paper(title="已保存小测")
        db.add(paper)
        db.flush()
        db.add(PaperQuestion(question_id=old["items"][0]["id"],paper_id=paper.id,order_index=1,score=5))
        db.commit()
    choose(bank, old, expected=409)
    state = review(bank,key)
    assert [row["paper_count"] for row in state["items"]] == [1,0]
    choose(bank,state)
    approved = review(bank,key)
    remove = {"action":"remove","proposal_id":key,"review_token":approved["review_token"],"confirmed":True}
    assert bank.client.post(URL,json=remove).status_code == 409
    assert bank.client.post(URL,json={**remove,"forget_undo":True}).status_code == 200
    assert not ws.records("corrections")
    assert bank.detail()[0]["review"] == "建议树形图验证。"
    assert call(bank.library,"get_correction_status",proposal_id=key)["isError"]


def test_ambiguous_commit_and_post_commit_export_never_write_twice(bank, monkeypatch):
    from sqlalchemy.orm import Session
    key = ok(bank.library, "propose_corrections", **proposal(bank))["proposal_id"]
    state = review(bank,key)
    original = Session.commit
    def commit_then_fail(session):
        original(session)
        raise RuntimeError("late failure")
    def fail(*args,**kwargs):
        raise RuntimeError("private export error")
    monkeypatch.setattr(Session,"commit",commit_then_fail)
    monkeypatch.setattr(bank.service,"schedule_database_export",fail)
    assert "warning" in choose(bank,state)
    assert review(bank,key)["counts"] == {"applied":1,"pending":1}
    choose(bank,state,expected=409)
    assert bank.backups == ["backup"]


def test_overlapping_reviews_cannot_double_commit(bank):
    from concurrent.futures import ThreadPoolExecutor
    key = ok(bank.library,"propose_corrections",**proposal(bank))["proposal_id"]
    state = review(bank,key)
    payload = dict(action="apply", proposal_id=key, review_token=state["review_token"], confirmed=True, numbers=[1,2])
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(bank.client.post,URL,json=payload) for _ in range(2)]
        assert sorted(job.result().status_code for job in jobs) == [200,409]
    assert bank.backups == ["backup"] and bank.exports == ["mcp_correction_apply"]
    assert review(bank,key)["counts"] == {"applied":2}


def test_text_only_image_and_reference_integrity(bank):
    from PIL import Image
    qid = bank.detail()[0]["id"]
    asset = bank.uploads/"diagram.png"
    Image.new("RGB",(10,20),"navy").save(asset)
    sha = hashlib.sha256(asset.read_bytes()).hexdigest()
    original_text = "如图，设 $x=1$，求 $x+1$。![](/static/uploads/diagram.png)"
    with bank.sessions() as db:
        q = db.get(Question,qid)
        q.content = original_text
        q.image_paths = ["/static/uploads/diagram.png"]
        q.tikz_code = "unchanged"
        q.review = "参见例1.1。"
        db.commit()
    q = bank.detail()[0]
    for bad in (original_text.replace("diagram.png","other.png"), original_text.split("!")[0]):
        assert call(bank.library,"propose_corrections",items=[fix(q,content=bad)])["isError"]
    key = ok(bank.library,"propose_corrections",items=[fix(q,review="参见例1.2。")])["proposal_id"]
    assert "交叉引用" in choose(bank,review(bank,key),expected=409)["detail"]
    key = ok(bank.library,"propose_corrections",items=[fix(q,content=original_text.replace("设","已知"))])["proposal_id"]
    choose(bank,review(bank,key))
    choose(bank,review(bank,key),action="undo")
    assert bank.detail()[0]["content"] == original_text
    assert hashlib.sha256(asset.read_bytes()).hexdigest() == sha
    with bank.sessions() as db:
        assert db.get(Question,qid).tikz_code == "unchanged"
        assert db.get(Question,qid).image_paths == ["/static/uploads/diagram.png"]

"""Mobile first-page response, permission boundary and legacy API invariants."""
import asyncio
import json
import secrets

import pytest

from mathbank.mobile_library import Desktop, Refused, _page_items
from mathbank.mobile_link import Link


def test_mobile_page_reuses_a_snapshot_and_hides_desktop_fields(client, db_session, tmp_path):
    import main
    from mathbank.database import Question

    for i in range(15):
        q = Question(content=f"本地联测 $x={i}$", answer_markdown=f"解答 {i}",
                     question_type="detailed_answer", difficulty="normal",
                     display_order=31-i, source="合成练习", review=f"评析 {i}")
        if i == 0:
            q.content += "\n![图](/static/uploads/synthetic.png)"
            q.image_paths = ["/static/uploads/synthetic.png"]
        db_session.add(q)
    db_session.commit()
    desktop = Desktop(main.app, local_token=main.LOCAL_TOKEN, settings=main.CURRICULUM_SETTINGS,
                      uploads_dir=main.UPLOAD_DIR, upload_prefix=main.UPLOAD_DIR_REL)
    link = Link(desktop, tmp_path)
    pair = secrets.token_hex(16)

    async def ask(action, data, scope="read"):
        return await link.dispatch(dict(pairing=pair, scope=scope, body=dict(action=action, data=data)))

    async def run():
        data = {"home": True, "expand": True, "page": 1}
        with pytest.raises(Refused, match="forbidden"):
            await ask("search", data, scope="sample")
        page = await ask("search", data)
        assert page["total"] == 15 and len(page["items"]) == 12
        assert page["config"] == await ask("config", {})
        assert [row["seq_num"] for row in page["items"]] == list(range(15, 3, -1))
        for row in page["items"]:
            assert row == await ask("detail", {"id": row["id"]})
            assert row["edit_revision"] and row["answer_markdown"]
        assert page["items"][0]["images"] == ["mb-image-0"]
        assert "mb-image-0" in page["items"][0]["content"]
        assert "/static/" not in json.dumps(page)
        older = await ask("search", {"page": 1})
        assert "config" not in older and "edit_revision" not in older["items"][0]
        assert "answer_markdown" not in older["items"][0]
        later = await ask("search", {"q": "本地联测", "page": 2, "expand": True})
        assert len(later["items"]) == 3 and later["items"][0]["seq_num"] == 3
        assert "config" not in later
        with pytest.raises(Refused, match="forbidden"):
            await ask("write", page["items"][0])
        with pytest.raises(Refused, match="invalid"):
            await ask("search", {"page": -1, "expand": True})
    asyncio.run(run())

    # Network input cannot opt in to the process-private ASGI flag.
    normal = client.get("/api/questions?page=1&page_size=12&expand=true&full_page=true",
                        headers={"X-Link-Home": "1", "mathbank.full_page": "true"})
    assert normal.status_code == 200
    assert not {"answer_markdown", "review", "edit_revision"}.intersection(normal.json()["items"][0])


def test_embedded_answers_have_per_item_and_per_page_byte_limits():
    row = dict(id=11, seq_num=3, content="已知", answer_markdown="闻"*21000, review="",
               image_paths=[], edit_revision="abc", knowledge_points=[])
    huge = {**row, "answer_markdown": "答"*30000, "content": "问"*1000}
    results = _page_items([huge] + [row]*11, True)
    assert len(results) == 12
    assert results[0]["truncated"] and len(results[0]["content"]) == 850
    assert "answer_markdown" not in results[0]
    assert sum("edit_revision" in item for item in results) == 4
    assert "edit_revision" not in _page_items([row], False)[0]
    # Older or incomplete snapshots must use the separate detail operation.
    assert "answer_markdown" not in _page_items([{**row, "edit_revision": ""}], True)[0]


def test_inline_image_uses_same_snapshot_and_avoids_answer_only_figures(tmp_path, monkeypatch):
    from mathbank import mobile_library as mobile

    calls = []
    desktop = Desktop(None, local_token="", settings=None, uploads_dir=tmp_path, upload_prefix="/static/uploads/")
    paths = [f"/static/uploads/figure{i}.png" for i in range(11)]
    source = dict(id=5, seq_num=4, content=f"文字![题图]({paths[10]})",
                  answer_markdown="".join(f"![解析图]({x})" for x in paths[:10]),
                  review="", image_paths=paths, edit_revision="rev", knowledge_points=[])

    async def read(data):
        calls.append("detail")
        return source

    def thumb(path, *args):
        calls.append(path)
        return {"image": "TEST"}

    monkeypatch.setattr(desktop, "detail", read)
    monkeypatch.setattr(mobile, "_thumbnail", thumb)
    payload = {"sequence": 4, "picture": True, "path": "/other"}
    q = asyncio.run(desktop.read("detail", payload, None))
    assert q["picture"] == {"ref": "mb-image-10", "image": "TEST"}
    assert calls == ["detail", paths[10]]
    assert "/static/" not in json.dumps(q)
    calls.clear()
    assert "picture" not in asyncio.run(desktop.read("detail", {"sequence": 4}, None))
    assert calls == ["detail"]
    monkeypatch.setattr(mobile, "INLINE_PICTURE_BYTES", 2)
    assert "picture" not in asyncio.run(desktop.read("detail", payload, None))
    data = dict(id=5, revision="rev", ref="mb-image-10")
    assert asyncio.run(desktop.read("image", {**data, "preload": True}, None)) == {"deferred": True}
    assert asyncio.run(desktop.read("image", data, None)) == {"image": "TEST"}
    with pytest.raises(Refused, match="stale"):
        asyncio.run(desktop.read("image", {**data, "revision": "old", "preload": True}, None))


def test_link_keyword_rules_match_desktop_before_pagination(client, db_session, tmp_path):
    import main
    from mathbank.database import Question
    from mathbank.question_search import MAX_SEARCH_RULES, MAX_SEARCH_RULE_KEYWORD

    for i in range(33):
        db_session.add(Question(
            content=f"集合交集 {i}" if i != 4 else "交集",
            answer_markdown="画数轴" if i != 3 else "列举",
            review="特殊讨论" if i % 3 == 0 else None,
            source="校本练习" if i != 2 else "模拟考试",
            tags="单元%_甲" if i != 1 else "单元二甲",
            question_type="detailed_answer", difficulty="normal" if i != 5 else "hard",
            display_order=i + 1,
        ))
    db_session.commit()
    desktop = Desktop(main.app, local_token=main.LOCAL_TOKEN, settings=main.CURRICULUM_SETTINGS,
                      uploads_dir=main.UPLOAD_DIR, upload_prefix=main.UPLOAD_DIR_REL)
    link = Link(desktop, tmp_path)
    pair = secrets.token_hex(16)
    rules = [
        {"field": field, "operator": operator, "keyword": keyword}
        for field, operator, keyword in (
            ("all", "include", "  交集  "), ("content", "include", "集合"),
            ("answer_markdown", "include", "数轴"), ("review", "exclude", "特殊"),
            ("source", "exclude", "模拟"), ("tags", "include", "%_"),
            ("all", "exclude", "无匹配"), ("content", "exclude", "问号?&page=999"),
        )
    ]

    def search(data):
        return asyncio.run(link.dispatch(dict(pairing=pair, scope="read", body=dict(action="search", data=data))))

    assert desktop.config()["keyword_rules"] == {"limit": MAX_SEARCH_RULES, "length": MAX_SEARCH_RULE_KEYWORD}
    assert search({"rules": []})["total"] == 33
    for number in (1, 2):
        args = {"page": number, "difficulty": "normal", "q": "练习", "qtype": "detailed_answer"}
        result = search({**args, "expand": True, "rules": rules, "page_size": 200})
        baseline = client.get("/api/questions", params={
            **args, "page_size": 12, "search_rule": [json.dumps(rule) for rule in rules],
        }).json()
        assert result["total"] == baseline["total"] == 18
        assert result["total_pages"] == 2
        assert [q["id"] for q in result["items"]] == [q["id"] for q in baseline["items"]]
    for bad in (None, {}, ["keyword"], [rules[0]] * 9, [{**rules[0], "extra": 1}],
                [{**rules[0], "operator": "or"}], [{**rules[0], "field": "image_paths"}],
                *([[{**rules[0], "keyword": k}] for k in ("a"*65, " ", "\0", "\ud800", 7)])):
        with pytest.raises(Refused, match="invalid"):
            search({"rules": bad})

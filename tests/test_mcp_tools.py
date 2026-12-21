"""Exercise both wire formats against synthetic libraries, without an app or a live database."""

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import threading
from functools import partial

from PIL import Image
import pytest

from mathbank import mcp_server as protocol, mcp_tools as tools, tiered_storage
from mathbank.agent_reads import AgentReader
from test_agent_reads import library
from test_tiered_storage import store, evict


ROOT = Path(__file__).resolve().parents[1]


def call(library, name, **params):
    return tools.call_tool(name, params, reader_factory=partial(AgentReader, library[0], uploads_dir=library[1]))


def ok(library, name, **params):
    result = call(library, name, **params)
    assert not result["isError"], result
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]


def update(library, sql, *params):
    db = sqlite3.connect(library[0])
    try:
        db.execute(sql, params)
        db.commit()
    finally:
        db.close()


def test_readonly_catalog_search_evidence_and_selection(library):
    before = hashlib.sha256(library[0].read_bytes()).digest()
    caps = ok(library, "get_capabilities")
    assert caps["query_read_only"] and caps["total_questions"] == 3
    assert caps["supports_question_creation"] and caps["supports_export"] and not caps["read_only"]
    assert caps["max_page_size"] == 20 and caps["max_batch_size"] == 10
    assert ok(library, "search_knowledge_points", query="函数递增")["items"][0]["code"] == "p1"
    candidate, = ok(library, "search_questions", knowledge_point_codes=["p1"])["items"]
    assert (candidate["id"], candidate["seq_num"]) == (3, 1)
    assert not {"content", "answer_markdown", "review", "assets"}.intersection(candidate)
    assert "trace" not in str(candidate)
    page = ok(library, "search_questions", query="函数", sort="asc", page_size=1)
    assert page["total"] == 2 and page["next_page"] == 2
    assert ok(library, "search_questions", query="x_y")["total"] == 1
    assert ok(library, "search_questions", query="100%")["total"] == 1
    assert ok(library, "search_questions", version_code="B", chapter="B章")["total"] == 1
    batch = ok(library, "get_questions", ids=[9, 1, 3])
    assert batch["missing_ids"] == [1] and [x["id"] for x in batch["items"]] == [9, 3]
    detail = ok(library, "get_questions", seq_nums=[1, 300])
    assert detail["missing_seq_nums"] == [300]
    item, = detail["items"]
    assert item["answer_markdown"] == "完整答案3" and "错印" in item["review"]
    assert item["revision_sha256"] == candidate["revision_sha256"]
    assert ok(library, "get_questions", ids=[3], profile="evidence")["items"][0]["knowledge_points"][0]["origin"]
    assert ok(library, "get_related_questions", seq_num=1)["items"][0]["id"] == 9
    assert ok(library, "get_related_questions", id=12)["related_status"] == "no_group"
    filters = {"query": "函数", "has_answer": True, "search_rules": [
        {"field": "source", "operator": "exclude", "keyword": "讲义B"}]}
    assert ok(library, "get_statistics", **filters, group_by=["source"])["groups"] == [
        {"source": "讲义A", "count": 1}]
    assert ok(library, "sample_questions", **filters, sample_size=3)["items"] == ok(
        library, "search_questions", **filters)["items"]
    sampled = ok(library, "sample_questions", sample_size=2, seed="课堂")
    assert sampled == ok(library, "sample_questions", sample_size=2, seed="课堂")
    assert len({item["id"] for item in sampled["items"]}) == 2
    assert hashlib.sha256(library[0].read_bytes()).digest() == before


@pytest.mark.parametrize(("tool", "params"), [
    ("get_questions", {}), ("get_questions", {"ids": []}), ("get_questions", {"ids": [True]}),
    ("get_questions", {"ids": [1], "seq_nums": [1]}), ("get_questions", {"ids": [3, 3]}),
    ("get_questions", {"ids": list(range(1, 12))}), ("get_questions", {"ids": ["3"]}),
    ("get_questions", {"ids": [3], "profile": "sql"}), ("get_capabilities", {"db_path": "/tmp/secret"}),
    ("search_questions", {"version_code": "xyz"}), ("search_questions", {"knowledge_point_codes": [""]}),
    ("search_questions", {"_cli_limit": -1}), ("search_questions", {"page_size": -1}),
    ("search_questions", {"page_size": 21}), ("search_questions", {"since": "2026-02-30"}),
    ("search_questions", {"search_rules": [{"field": "content", "keyword": "1"}] * 9}),
    ("get_statistics", {"group_by": ["1;DELETE FROM questions"]}), ("get_statistics", {"limit": -1}),
    ("get_related_questions", {"seq_num": 1, "id": 3}), ("get_related_questions", {"seq_num": 9999}),
    ("get_question_images", {"id": 3, "role": "reference"}), ("get_question_images", {"id": 3, "index": 0}),
    ("get_question_images", {"id": 3, "path": "/etc/passwd"}), ("sample_questions", {"sample_size": 101}),
    ("execute_sql", {"query": "anything"}), ("get_capabilities", {"include_local_paths": True}),
])
def test_reject_invalid_or_unbounded(library, tool, params):
    result = call(library, tool, **params)
    assert result["isError"] and "structuredContent" not in result
    assert str(library[0].parent) not in str(result)


def test_image_roles_reference_limits_and_no_hydration(library, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("read-only image retrieval may not hydrate a file")

    monkeypatch.setattr(tiered_storage, "hydrate", forbidden)
    for i, name in enumerate(("body", "answer", "review", "secret")):
        path = library[1] / f"{name}.png"
        Image.new("RGB", (14 + i, 18)).save(path)
        path.write_bytes(path.read_bytes() + b"PRIVATE_TRAILER")
    update(library, "UPDATE questions SET content=?,answer_markdown=?,review=?,image_paths=?,"
           "tikz_reference_image_path=?,content_tikz_assets=? WHERE id=3",
           "![](/static/uploads/body.png)", "![](/static/uploads/answer.png)",
           "![](/static/uploads/review.png)", '["/static/uploads/secret.png","/static/uploads/lost.png"]',
           "/static/uploads/secret.png", '[{"image_path":"/static/uploads/body.png",'
           '"reference_image_path":"/static/uploads/secret.png","tikz_code":"code","instruction":"private"}]')
    item, = ok(library, "get_questions", ids=[3], profile="evidence")["items"]
    assert "secret.png" not in str(item) and "private" not in str(item) and "local_path" not in str(item)
    assert item["image_count"] == 4 and "missing" in str(item["assets"])
    for i, role in enumerate(("content", "answer", "review")):
        result = call(library, "get_question_images", seq_num=1, role=role)
        assert result["structuredContent"]["id"] == 3
        image = result["content"][1]
        assert image["type"] == "image" and image["mimeType"] == "image/png"
        raw = base64.b64decode(image["data"], validate=True)
        assert b"PRIVATE_TRAILER" not in raw
        with Image.open(io.BytesIO(raw)) as opened:
            assert opened.size == (14 + i, 18)
    assert call(library, "get_question_images", id=3, index=2)["isError"]
    assert call(library, "get_question_images", id=3, index=3)["isError"]
    assert not (library[1] / "lost.png").exists()
    monkeypatch.setattr(tools, "IMAGE_LIMIT", 4)
    assert call(library, "get_question_images", id=3)["isError"]
    monkeypatch.setattr(tools, "TEXT_LIMIT", 128)
    assert call(library, "get_questions", ids=[3])["isError"]


def test_no_reference_only_images_or_external_paths(library):
    update(library, "UPDATE questions SET tikz_reference_image_path='secret.png',"
           "image_paths='[\"secret.png\"]' WHERE id=3")
    assert not ok(library, "search_questions", source="讲义A")["items"][0]["has_images"]
    assert call(library, "get_question_images", id=3)["isError"]
    outside = library[0].parent / "outside.png"
    Image.new("RGB", (1, 1)).save(outside)
    try:
        (library[1] / "link.png").symlink_to(outside)
    except OSError:
        pass
    for path in ("https://example.org/test.png", str(outside), "/static/uploads/../outside.png",
                 "/static/uploads/link.png"):
        update(library, "UPDATE questions SET image_paths=? WHERE id=3", json.dumps([path]))
        assert call(library, "get_question_images", id=3)["isError"]


def test_readable_cold_image_does_not_write_catalog_or_restore(library, store, monkeypatch):
    storage, root, _, online, now = store
    uploads = root / "static/uploads"
    image = uploads / "figure.png"
    Image.new("RGB", (15, 11)).save(image)
    if os.name == "nt":
        # The macOS volume writer creates directories via POSIX dir_fd.
        # Supply only that operation for our synthetic disk. Keep the actual
        # copy, hash, eviction, catalog checks and MCP reads on Windows.
        monkeypatch.setattr(storage, "_mkdir_external", lambda path: path.mkdir(parents=True, exist_ok=True))
    evict(storage, now)
    assert not image.exists()
    update(library, "UPDATE questions SET content='![](/static/uploads/figure.png)' WHERE id=3")
    before = storage.index.read_bytes()
    connect = sqlite3.connect

    def read_only(database, *args, **kwargs):
        assert "mode=ro" in database
        return connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", read_only)
    tiered_storage.TieredStorage(root=root, state_dir=storage.state_dir, config=storage.config)
    assert ok((library[0], uploads), "get_question_images", id=3)["width"] == 15
    online[0] = False
    assert call((library[0], uploads), "get_question_images", id=3)["isError"]
    assert before == storage.index.read_bytes() and not image.exists()


def test_isolated_stdio_with_no_app_and_no_database_creation(tmp_path, library):
    root = tmp_path / "带 空格 #库"
    shutil.copytree(ROOT / "mathbank", root / "mathbank", ignore=shutil.ignore_patterns("__pycache__", "*.db*", ".env*"))
    (root / "scripts").mkdir()
    script = root / "scripts" / "mathbank_mcp.py"
    shutil.copy2(ROOT / "scripts" / script.name, script)
    env = dict(os.environ, PYTHONIOENCODING="cp936", PYTHONPATH=str(ROOT))
    source = [
        {"method": "initialize", "id": 1, "params": {"protocolVersion": protocol.LEGACY[0]}},
        {"method": "notifications/initialized"},
        {"method": "tools/list", "id": 2},
        {"method": "tools/call", "id": 3, "params": {"name": "get_questions", "arguments": {"seq_nums": [1]}}},
        {"method": "tools/call", "id": 4, "params": {"name": "write"}},
    ]

    def run():
        data = "".join(json.dumps({"jsonrpc": "2.0", **m}) + "\n" for m in source)
        p = subprocess.run([sys.executable, "-IBu", str(script)], input=data.encode(), capture_output=True,
                           timeout=20, check=True, cwd=tmp_path, env=env)
        assert p.stderr == b""
        return {r["id"]: r for r in map(json.loads, p.stdout.splitlines())}

    db = root / "math_question_bank.db"
    assert run()[3]["result"]["isError"] and not db.exists()
    shutil.copy2(library[0], db)
    before = db.read_bytes()
    frames = run()
    assert frames[1]["result"]["protocolVersion"] == protocol.LEGACY[0]
    catalog = frames[2]["result"]["tools"]
    assert len(catalog) == 22
    assert all(not t["inputSchema"]["additionalProperties"] for t in catalog)
    assert {t["name"] for t in catalog if not t["annotations"]["readOnlyHint"]} == {
        "submit_questions", "commit_import", "export_paper", "stage_paper", "propose_corrections"}
    assert frames[3]["result"]["structuredContent"]["items"][0]["content"] == "证明 x_y 是函数"
    assert frames[4]["error"]["code"] == -32602
    assert before == db.read_bytes()
    assert not any((root / name).exists() for name in (".system_generated", "data_backup", ".env", "static"))


def test_modern_discovery_bad_frames_and_bounded_input(monkeypatch):
    meta = {"io.modelcontextprotocol/protocolVersion": protocol.MODERN, "io.modelcontextprotocol/clientCapabilities": {}}
    requests = [
        ("server/discover", {"_meta": meta}), ("tools/list", {"_meta": meta}),
        ("tools/list", {"_meta": {"io.modelcontextprotocol/protocolVersion": "2099-01-01"}}),
        ("tools/call", {"_meta": meta, "name": "get_capabilities"}),
        ("tools/call", {"name": "get_capabilities"}), ("questions/delete", {"_meta": meta}),
    ]
    monkeypatch.setattr(protocol, "call_tool", lambda *a, **k: {"content": [], "isError": False})
    data = b"bad json\n" + b"a" * (protocol.MAX_LINE + 50) + b"\n"
    for i, (method, params) in enumerate(requests):
        data += json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}).encode() + b"\n"
    out = io.BytesIO()
    protocol.run_stdio(io.BytesIO(data), out)
    results = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [r["error"]["code"] for r in results[:2]] == [-32700, -32700]
    response = {r["id"]: r for r in results[2:]}
    assert response[0]["result"]["supportedVersions"][0] == protocol.MODERN
    assert response[1]["result"]["cacheScope"] == "private"
    assert response[2]["error"]["code"] == -32022
    assert response[3]["result"]["resultType"] == "complete"
    assert response[4]["error"]["code"] == -32600 and response[5]["error"]["code"] == -32601


def test_cancel_does_not_send_result(monkeypatch):
    entered, finish = threading.Event(), threading.Event()

    def slow(*args, cancelled):
        entered.set()
        assert finish.wait(3) and cancelled()
        return {"content": []}

    monkeypatch.setattr(protocol, "call_tool", slow)
    out = io.BytesIO()
    with protocol.ThreadPoolExecutor(max_workers=1) as worker:
        session = protocol._Session(out, worker)
        session.dispatch({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "old"}})
        session.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "get_capabilities"}})
        assert entered.wait(3)
        session.dispatch({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 2}})
        session.dispatch({"jsonrpc": "2.0", "id": 3, "method": "ping"})
        finish.set()
    assert [json.loads(line)["id"] for line in out.getvalue().splitlines()] == [1, 3]


@pytest.mark.parametrize("modern", [False, True])
def test_prompt_discovery_and_customization_need_no_database_or_tool_calls(monkeypatch, modern):
    from mathbank.mcp_prompts import examples

    def forbidden(*args, **kwargs):
        pytest.fail("prompt discovery must not execute a tool or open a library")

    monkeypatch.setattr(protocol, "call_tool", forbidden)
    monkeypatch.setattr(AgentReader, "__enter__", forbidden)
    meta = {"_meta": {"io.modelcontextprotocol/protocolVersion": protocol.MODERN}} if modern else {}
    requests = [
        ("server/discover", {}) if modern else ("initialize", {"protocolVersion": protocol.LEGACY[0]}),
        ("prompts/list", {}),
        ("prompts/get", {"name": "plan_practice", "arguments": {"topic": "等差数列"}}),
        ("prompts/get", {"name": "follow_up_quiz", "arguments": {"title": "函数测验"}}),
        ("prompts/get", {"name": "unknown"}),
        ("prompts/get", {"name": "read_figures", "arguments": {"path": "/tmp/private"}}),
        ("prompts/get", {"name": "export_pair", "arguments": {"topic": "x\nprivate"}}),
        ("prompts/get", {"name": "export_pair", "arguments": {"topic": "x" * 81}}),
        ("prompts/get", {"name": "export_pair", "arguments": {"topic": True}}),
        ("prompts/list", {"cursor": "private"}),
    ]
    for item in examples():
        requests.append(("prompts/get", {"name": item["name"]}))
    wire = b"".join(json.dumps(dict(jsonrpc="2.0", id=n, method=method, params={**meta, **args})).encode() + b"\n"
                    for n, (method, args) in enumerate(requests))
    out = io.BytesIO()
    protocol.run_stdio(io.BytesIO(wire), out)
    frames = {f["id"]: f for f in map(json.loads, out.getvalue().splitlines())}
    assert frames[0]["result"]["capabilities"]["prompts"] == {"listChanged": False}
    prompts = frames[1]["result"]["prompts"]
    assert [p["name"] for p in prompts] == [e["name"] for e in examples()]
    assert len(prompts) == 5
    assert "等差数列" in frames[2]["result"]["messages"][0]["content"]["text"]
    assert "函数测验" in frames[3]["result"]["messages"][0]["content"]["text"]
    assert all(frames[n]["error"]["code"] == -32602 for n in range(4, 10))
    assert "/tmp/private" not in out.getvalue().decode()
    for n, example in enumerate(examples(), 10):
        assert frames[n]["result"]["messages"] == [{"role": "user", "content": {"type": "text", "text": example["text"]}}]
        assert ("resultType" in frames[n]["result"]) == modern

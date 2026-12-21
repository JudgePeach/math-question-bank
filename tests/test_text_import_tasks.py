"""Batch text imports in a source-only checkout with synthetic papers and a local stub."""

import io
import json
import re
import stat
import threading
import time
import uuid
import zipfile
from unittest.mock import MagicMock

import pytest
from PIL import Image

from mathbank import tex_project
from mathbank.document_task_store import DocumentTaskStore, DurableDocumentTasks
from mathbank.tex_project import prepare_tex_project, read_project


def archive(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as handle:
        for name, content in files.items():
            handle.writestr(name, content)
    return out.getvalue()


def picture(color):
    buffer = io.BytesIO()
    Image.new("RGB", (10, 20), color).save(buffer, format="PNG")
    return buffer.getvalue()


def test_project_expands_reachable_files_in_order_and_keeps_literal_examples():
    project = archive({
        "数学/main.tex": r"""\documentclass{exam}
\input{宏}
\title{函数期中卷}
\begin{document}
% \input{missing}
\verb|\input{missing}|
\begin{verbatim}
\include{missing}
\end{verbatim}
\input{试题/一}
\include{试题/二.tex}
\subfile{末题}
\end{document}
\input{unused}""",
        "数学/宏.tex": r"\newcommand{\R}{\mathbb{R}}",
        "数学/试题/一.tex": r"\question 甲 $x\in\R$ \input 图/补充".encode("gb18030"),
        "数学/试题/图/补充.tex": r"乙 \includegraphics{first}",
        "数学/试题/图/first.PNG": picture("blue"),
        "数学/试题/二.tex": r"\question 丙 \input{试题/图/另一个}",
        "数学/试题/图/另一个.tex": "丁",
        "数学/末题.tex": r"\documentclass[main.tex]{subfiles}\begin{document}\question 戊\end{document}",
        "数学/未用.tex": "不得进入拆题请求",
        "数学/.hidden.tex": "忽略",
        "__MACOSX/._main.tex": "忽略",
        "数学/ignored.pdf": b"%PDF",
    })
    prepared, images = prepare_tex_project(read_project(project))
    text = prepared["model_source"]
    assert prepared["title"] == "函数期中卷"
    assert r"$x\in\mathbb{R}$" in text and "不得进入" not in text
    assert "documentclass" not in text
    assert [text.index(c) for c in "甲乙丙丁戊"] == sorted(text.index(c) for c in "甲乙丙丁戊")
    assert r"\verb|\input{missing}|" in text
    assert list(images) == ["数学/试题/图/first.PNG"]
    assert prepared["diagnostics"]["tex_project"]["visits"] == 7
    assert prepared["diagnostics"]["question_count_estimate"] == 3


def test_project_resolves_imports_and_only_uses_explicit_root():
    paper, _ = prepare_tex_project(read_project(archive({
        "exam.TEX": r"\begin{document}\import{parts/}{a}\end{document}",
        "parts/a.tex": r"\input{b}\subimport{more/}{c.tex}",
        "parts/b.tex": "第一题",
        "parts/more/c.tex": r"\input{../d}",
        "parts/d.tex": "第二题",
    })))
    assert paper["model_source"].split() == ["第一题", "第二题"]


@pytest.mark.parametrize("files,reason", [
    ({"main.tex": r"\input{../escape}"}, "越界"),
    ({"main.tex": r"\input{/etc/passwd}"}, "相对路径"),
    ({"main.tex": r"\include{\chaptername}"}, "静态"),
    ({"main.tex": r"\input{a}", "a.tex": r"\include{main}"}, "循环"),
    ({"main.tex": r"\input{missing}"}, "missing"),
    ({"x/main.tex": "1", "y/main.tex": "2"}, "唯一"),
    ({"main.tex": "1", "MAIN.TEX": "2"}, "同名"),
    ({"main.tex": "1", "../ignored.txt": "2"}, "相对路径"),
    ({"main.tex": r"\includeonly{a}\include{b}"}, "includeonly"),
])
def test_invalid_project_is_never_silently_truncated(files, reason):
    with pytest.raises(ValueError, match=reason):
        prepare_tex_project(read_project(archive(files)))


def test_symlink_broken_zip_and_repeat_expansion_limits(monkeypatch):
    link = zipfile.ZipInfo("main.tex")
    link.external_attr = (stat.S_IFLNK | 0o777) << 16
    with pytest.raises(ValueError, match="链接"):
        read_project(archive({link: "secret.tex"}))
    with pytest.raises(ValueError, match="ZIP"):
        read_project(b"broken")
    files = {"main.tex": br"\input{a}" * 3, "a.tex": b"x" * 20}
    monkeypatch.setattr(tex_project, "MAX_TEX_BYTES", 50)
    with pytest.raises(ValueError, match="超"):
        prepare_tex_project(files)
    with pytest.raises(ValueError):
        read_project(archive({"main.tex": b"X" * 50000}))


@pytest.fixture
def api(client, monkeypatch, tmp_path):
    import main
    from mathbank import ai_http

    monkeypatch.setenv("PREFER_PARSE_MODEL", "BAILIAN/qwen3.7-max")
    monkeypatch.setenv("ALI_BAILIAN_API_KEY", "batch-test-key")
    monkeypatch.setenv("ALI_BAILIAN_API_BASE", "https://batch-test.invalid/v1/")
    store = DocumentTaskStore(tmp_path / "jobs")
    manager = DurableDocumentTasks(store=store, max_workers=2, max_queue=1)
    monkeypatch.setattr(main, "DOCUMENT_TASKS", manager)
    monkeypatch.setattr(main, "DOCUMENT_TASK_STORE", store)
    monkeypatch.setattr(main, "DOCUMENT_TASK_INPUTS", {})
    calls = []

    def respond(_url, **kwargs):
        source = kwargs["json"]["messages"][1]["content"]
        calls.append(source)
        content = re.sub(r'<[^>]*id="(MBM_[^"]+)"[^>]*>.*?</[^>]+>', r"[[\1]]", source, flags=re.S)
        # The splitter emits only the question, not the Markdown paper title.
        content = re.sub(r"^# [^\n]*\n", "", content)
        response = MagicMock(status_code=200)
        payload = {"questions": [{
            "content": content, "question_type": "detailed_answer", "answer_markdown": "",
            "difficulty": "normal", "category_compulsory": "必修一",
            "category_chapter": "1. 集合与常用逻辑用语", "referenced_images": [],
        }]}
        response.json.return_value = {"choices": [{"finish_reason": "stop",
            "message": {"content": json.dumps(payload, ensure_ascii=False)}}]}
        return response

    monkeypatch.setattr(ai_http, "robust_request_post", respond)
    client.headers.update({"X-Local-Token": main.LOCAL_TOKEN})
    yield client, calls, manager
    manager.shutdown()


def upload(client, name, content, request_id=None, *, parts=()):
    files = [("file", (name, content))] if name else []
    files.extend(("files", part) for part in parts)
    return client.post("/api/upload/text-task", files=files,
        data={"client_request_id": request_id or uuid.uuid4().hex, "paper_title": "默认标题"})


def terminal(client, task_id):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        task = client.get(f"/api/tasks/{task_id}/status").json()
        if task["status"] in {"completed", "error", "cancelled"}:
            return task
        time.sleep(.01)
    pytest.fail(f"未收到终态 {task_id}")


def test_text_route_preserves_format_title_formula_and_original_on_replay(api):
    client, calls, _ = api
    for filename, source, title in [
        ("一.TeX", r"\title{集合卷}\begin{document}1. 已知 $x+1$，求值。\end{document}", "集合卷"),
        ("二.MD", "# 增长率卷\n1. 增长率 20%，计算 $x+1$。", "增长率卷"),
    ]:
        request_id = uuid.uuid4().hex
        original = source.encode("gb18030")
        first = upload(client, filename, original, request_id)
        assert first.status_code == 200, first.text
        task_id = first.json()["task_id"]
        assert upload(client, filename, original, request_id).json()["task_id"] == task_id
        assert upload(client, filename, b"changed", request_id).status_code == 409
        task = terminal(client, task_id)
        assert task["status"] == "completed", task.get("error")
        assert task["paper_title"] == task["data"][0]["source"] == title
        assert task["diagnostics"]["math_locks_created"] == task["diagnostics"]["math_locks_restored"] == 1
        assert "$x+1$" in task["data"][0]["content"]
        assert client.get(f"/api/tasks/{task_id}/source").content == original
        assert client.get(f"/api/tasks/by-request/{request_id}/status").json()["task_id"] == task_id
        assert "document_input" not in task
    assert len(calls) == 2 and "20%" in calls[1]


def test_folder_and_zip_equivalence_and_distinct_chapter_images(api):
    client, calls, _ = api
    files = {
        "main.tex": r"\begin{document}1. 如图 \input{A/q}\input{B/q}\end{document}",
        "A/q.tex": r"甲\includegraphics{plot.png}", "B/q.tex": r"乙\includegraphics{plot.png}",
        "A/plot.png": picture("red"), "B/plot.png": picture("blue"),
        "other.tex": "不会发送",
    }
    resp = upload(client, None, None, "folder-001", parts=files.items())
    assert resp.status_code == 200, resp.text
    first = resp.json()["task_id"]
    assert upload(client, None, None, "folder-001", parts=reversed(files.items())).json()["task_id"] == first
    second = upload(client, "exam.ZIP", archive(files)).json()["task_id"]
    results = []
    for tid in (first, second):
        result = terminal(client, tid)
        assert result["status"] == "completed", result.get("error")
        assert result["diagnostics"]["tex_project"]["files"] == ["main.tex", "A/q.tex", "B/q.tex"]
        paths = result["data"][0]["image_paths"]
        assert len(paths) == 2 and len(set(paths)) == 2
        assert result["data"][0]["content"].count("![插图](") == 2
        assert all(path in result["data"][0]["content"] and tid in path for path in paths)
        assert client.get(f"/api/tasks/{tid}/source").headers["content-type"] == "application/zip"
        results.extend(paths)
    assert len(set(results)) == 4
    assert len(calls) == 2 and calls[0] == calls[1] and "不会发送" not in calls[0]


def test_invalid_or_incomplete_source_skips_model_and_keeps_other_jobs(api):
    client, calls, _ = api
    for filename, raw, reason in [
        ("main.tex", br"\input{a}", "工程"),
        ("bad.zip", archive({"main.tex": r"\input{b}"}), "找不到"),
        ("empty.zip", archive({"main.tex": r"\begin{document} \end{document}"}), "正文"),
    ]:
        task = terminal(client, upload(client, filename, raw).json()["task_id"])
        assert task["status"] == "error" and reason in task["error"]
    assert not calls
    good = upload(client, "含图.MD", "1. 求面积 ![图](a.png)", parts=[("a.png", picture("red"))])
    result = terminal(client, good.json()["task_id"])
    assert result["status"] == "completed", result.get("error")
    assert len(calls) == 1 and len(result["data"][0]["image_paths"]) == 1


def test_text_and_binary_tasks_share_capacity_and_cancellation(api, monkeypatch):
    import main

    client, calls, manager = api
    entered = [threading.Event(), threading.Event()]
    release = threading.Event()

    def occupy(index):
        def worker(task_id, *_args, **_kwargs):
            entered[index].set()
            release.wait(8)
            manager.complete(task_id, data=[])
        return worker

    monkeypatch.setattr(main, "run_docx_parsing_task", occupy(0))
    monkeypatch.setattr(main, "run_text_parsing_task", occupy(1))
    try:
        word = client.post("/api/upload/docx-task", files={"file": ("A.docx", b"PK\x03\x04test")})
        first = upload(client, "B.tex", b"A")
        assert word.status_code == first.status_code == 200
        assert all(event.wait(3) for event in entered)
        queued = upload(client, "C.md", b"B")
        assert queued.status_code == 200
        assert upload(client, "D.md", b"C").status_code == 429
        task_id = queued.json()["task_id"]
        assert client.post(f"/api/tasks/{task_id}/cancel").status_code == 200
        assert terminal(client, task_id)["status"] == "cancelled"
    finally:
        release.set()
    assert not calls


def test_eight_actual_papers_can_enter_parser_and_ninth_waits(client, monkeypatch, tmp_path):
    import main
    from mathbank import ai_http
    from mathbank.processing_limits import resolve_processing_limits

    limits = resolve_processing_limits({})
    assert limits.document_workers == 8
    store = DocumentTaskStore(tmp_path / "jobs")
    manager = DurableDocumentTasks(store=store, max_workers=limits.document_workers,
                                    max_queue=limits.document_queue)
    monkeypatch.setattr(main, "DOCUMENT_TASKS", manager)
    monkeypatch.setattr(main, "DOCUMENT_TASK_STORE", store)
    monkeypatch.setenv("PREFER_PARSE_MODEL", "BAILIAN/qwen3.7-max")
    monkeypatch.setenv("ALI_BAILIAN_API_KEY", "batch-test-key")
    monkeypatch.setenv("ALI_BAILIAN_API_BASE", "https://batch-test.invalid/v1/")
    client.headers.update({"X-Local-Token": main.LOCAL_TOKEN})
    ready, release, lock = threading.Event(), threading.Event(), threading.Lock()
    calls, active = [], set()

    def wait_at_provider(_url, **kwargs):
        source = kwargs["json"]["messages"][1]["content"]
        with lock:
            calls.append(source)
            active.add(source)
            if len(active) == 8:
                ready.set()
        try:
            assert release.wait(10)
        finally:
            with lock:
                active.remove(source)
        response = MagicMock(status_code=200)
        payload = {"questions": [{"content": source, "question_type": "detailed_answer",
            "category_compulsory": "必修一", "category_chapter": "1. 集合与常用逻辑用语",
            "answer_markdown": "", "referenced_images": []}]}
        response.json.return_value = {"choices": [{"finish_reason": "stop",
            "message": {"content": json.dumps(payload, ensure_ascii=False)}}]}
        return response

    monkeypatch.setattr(ai_http, "robust_request_post", wait_at_provider)
    try:
        jobs = [upload(client, f"卷{i}." + ("tex" if i % 2 else "md"), f"1. 计算第{i}个值。").json()["task_id"]
                for i in range(9)]
        assert ready.wait(5)
        assert len(active) == len(calls) == 8
        assert client.get(f"/api/tasks/{jobs[-1]}/status").json()["status"] == "pending"
        assert client.get("/healthz").json()["ready"]
        release.set()
        for i, job in enumerate(jobs):
            task = terminal(client, job)
            assert task["status"] == "completed", task.get("error")
            assert f"第{i}个" in task["data"][0]["content"]
        assert len(set(calls)) == len(calls) == 9
    finally:
        release.set()
        manager.shutdown()


def test_manual_retry_reuses_text_source_and_task_id(api, monkeypatch):
    from mathbank import ai_http
    client, calls, manager = api
    stub = ai_http.robust_request_post
    monkeypatch.setattr(ai_http, "robust_request_post", lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("临时错误")))
    task_id = upload(client, "卷.md", "1. 求值。").json()["task_id"]
    first = terminal(client, task_id)
    assert first["status"] == "error" and first["can_resume"]
    with manager._lock:
        future = manager._records[task_id].future
    if future is not None:
        future.result(timeout=3)
    monkeypatch.setattr(ai_http, "robust_request_post", stub)
    response = client.post(f"/api/tasks/{task_id}/resume")
    assert response.status_code == 200, response.text
    assert response.json()["task_id"] == task_id
    assert terminal(client, task_id)["status"] == "completed"
    assert client.post(f"/api/tasks/{task_id}/resume").status_code == 409
    assert calls == ["1. 求值。"]


def test_graphic_path_and_comment_between_input_and_filename():
    files = {"main.tex": br"\graphicspath{{figures/}}\begin{document}\input% name" + b"\n{a}" + br"\end{document}",
             "figures/item.png": picture("blue"), "a.tex": br"1. \includegraphics{item}"}
    prepared, images = prepare_tex_project(files)
    assert prepared["model_source"] == r"1. \includegraphics{figures/item.png}"
    assert list(images) == ["figures/item.png"]


def test_project_images_keep_answer_anchor_and_literal_code():
    from mathbank.document_text_api import _map_project_images
    raw = r"\verb|\includegraphics{A/x.png}|"
    question = {"content": raw, "answer_markdown": r"\includegraphics[width=2cm]{A/x.png}"}
    _map_project_images(question, {"A/x.png": "/static/uploads/tmp/demo.png"}, {})
    assert question["content"] == raw
    assert question["answer_markdown"] == "![插图](/static/uploads/tmp/demo.png)"


@pytest.mark.parametrize("macro,call", [(r"\newcommand{\X}{\X\X\X\X}", r"\X\X"),
                                          (r"\newcommand{\X}[1]{#1#1#1#1}", r"\X{012345678901234567890123456789}")])
def test_macro_growth_also_has_a_bound(monkeypatch, macro, call):
    from mathbank import tex_helper
    monkeypatch.setattr(tex_helper, "MAX_TEX_BYTES", 100)
    with pytest.raises(ValueError, match="宏展开"):
        tex_helper.prepare_tex_source(macro + r"\begin{document}" + call + r"\end{document}")

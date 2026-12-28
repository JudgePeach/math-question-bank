"""Use a real stdio client and the teacher's browser. No production library or model keys."""
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import zipfile

from test_mcp_setup_browser import assistant_app, pytestmark  # noqa: F401


def rpc(entry, name, **arguments):
    frames = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25",
         "capabilities": {}, "clientInfo": {"name": "classroom-test", "version": "1"}}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
    ]
    data = b"".join(json.dumps({"jsonrpc": "2.0", **item}).encode() + b"\n" for item in frames)
    process = subprocess.run([entry["command"], *entry["args"]], input=data, capture_output=True,
                             timeout=60, check=True)
    result = json.loads(process.stdout.splitlines()[-1])
    assert "error" not in result and not result["result"].get("isError"), result
    return result["result"]


def test_material_to_review_then_export_without_model_calls(assistant_app, tmp_path):
    from PIL import Image
    from playwright.sync_api import sync_playwright, expect
    import re

    url, config = assistant_app
    errors, requests = [], []
    with sync_playwright() as pw:
        browser = getattr(pw, os.environ.get("MATHBANK_TEST_ENGINE", "chromium")).launch(
            executable_path=os.environ.get("MATHBANK_TEST_BROWSER_PATH"))
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 960})
            page.set_default_timeout(14000)
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("request", lambda r: requests.append(r.url))

            def restrict(route):
                link = route.request.url
                if link.endswith("/api/version/check-update"):
                    return route.fulfill(json={"has_update": False})
                if not link.startswith(url + "/") or "/api/ai/" in link:
                    return route.abort()
                route.continue_()

            page.route("**/*", restrict)
            page.goto(url)
            page.locator("#appNavSettings").click()
            page.locator("#btn-settings-assistant").click()
            state = page.locator("#assistantState")
            expect(state).to_have_text("未配置")
            expect(page.locator("#assistantPermissions")).to_have_count(0)
            page.locator("#assistantConfigure").click()
            expect(state).to_have_text("已配置")
            expect(page.locator("#assistantFeedback")).to_contain_text("22 个工具")
            entry = json.loads(config.read_bytes())["mcpServers"]["mathbank"]
            assert len(entry["args"]) == 2
            page.keyboard.press("Escape")
            expect(page.locator("#settingsModal")).to_be_hidden()
            page.locator("#appNavImport").click()
            page.locator("#assistantImportPanel summary").click()
            source = tmp_path / "课堂检测.png"
            Image.new("RGB", (120, 80), "navy").save(source)
            page.locator("#assistantMaterialFile").set_input_files(source)
            # Intercept the clipboard in this isolated tab, leaving the user's clipboard intact.
            page.evaluate("""Object.defineProperty(navigator, 'clipboard', {value: {
                writeText: async text => {window.copiedTask = text}
            }})""")
            for label, commit in (("复制入库任务", True), ("复制待审任务", False)):
                page.locator("#assistantMaterials button").filter(has_text=label).click()
                expect(page.locator("#assistantIntakeMessage")).to_contain_text("任务已复制")
                task = page.evaluate("window.copiedTask")
                assert all(s in task for s in (r"\begin{choices}", r"\item", r"\end{choices}", r"\fillin",
                                               "[[图1]]", "format_issues"))
                assert ("commit_import" in task) == commit
            # Capture the actual local material ID without querying another profile.
            root = tmp_path / "临时 MathBank"
            shared = root / ".system_generated/assistant"
            material, = [p.name for p in (shared / "materials").iterdir() if re.fullmatch("[a-f0-9]{32}", p.name)]
            image = rpc(entry, "read_import_material", material_id=material)
            assert image["content"][1]["type"] == "image" and image["structuredContent"]["width"] == 120
            catalog = rpc(entry, "get_import_catalog")["structuredContent"]
            book, chapters = next(iter(catalog["curriculum"].items()))
            proposal = dict(content="已知 $x=3$，求 $x^2$。[[图1]]", answer_markdown="ANSWERFLAG $9$",
                            review="助手补解", source="课堂检测", question_type="detailed_answer", difficulty="normal",
                            category_compulsory=book, category_chapter=chapters[0],
                            figures=[{"page": 1, "box": [0, 0, 500, 500]}])
            submitted = rpc(entry, "submit_questions", title="课堂检测", material_id=material, questions=[proposal])
            key = submitted["structuredContent"]["batch_id"]
            assert rpc(entry, "get_statistics")["structuredContent"]["total"] == 0
            page.locator("#assistantRefreshBatches").click()
            button = page.locator("#assistantBatches button").first
            button.click()
            card = page.locator("#parsed-card-0")
            expect(card).to_be_visible()
            expect(card.locator(".card-answer-textarea")).to_have_value("ANSWERFLAG $9$")
            assert "/static/uploads/tmp/" in card.locator(".card-content-textarea").input_value()
            assert not any("/check-duplicates" in r for r in requests)
            card.locator(".mb-assistant-review textarea").fill("课堂复核通过")
            button.click()
            expect(page.locator("#assistantIntakeMessage")).to_contain_text("已保留")
            expect(card.locator(".mb-assistant-review textarea")).to_have_value("课堂复核通过")
            card.locator(".card-save-btn").click()
            expect(card.locator(".card-status-badge")).to_have_text("已导入")
            expect(page.locator("#assistantBatches")).to_contain_text("1 题已入库")
            assert rpc(entry, "get_submission_status", batch_id=key)["structuredContent"]["status"] == "saved"
            assert any("/check-duplicates" in r for r in requests)
            assert not any("/api/ai/" in r or "/api/ocr" in r or "/api/upload/" in r for r in requests)
            with sqlite3.connect((root / "math_question_bank.db").as_uri() + "?mode=ro", uri=True) as db:
                row, = db.execute("SELECT content,review,source FROM questions").fetchall()
                assert row[1:] == ("课堂复核通过", "课堂检测")
                assert "/tmp/" not in row[0]
            data = rpc(entry, "get_question_images", seq_num=1)["structuredContent"]
            assert data["width"] == 60 and data["height"] == 40
            file = rpc(entry, "export_paper", seq_nums=[1], title="课堂检测", format="tex")["structuredContent"]
            page.locator("#appNavSettings").click()
            page.locator("#btn-settings-assistant").click()
            expect(state).to_have_text("已配置")
            page.locator("#assistantOutputs summary").click()
            expect(page.locator("#assistantExportList")).to_contain_text(file["filename"])
            with page.expect_download() as download:
                page.locator("#assistantExportList button").first.click()
            raw = download.value.path().read_bytes()
            assert raw == Path(file["local_path"]).read_bytes()
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                assert b"ANSWERFLAG" not in archive.read("试卷正文.tex")
                assert "参考答案与解析.tex" not in archive.namelist()
                assert any(n.startswith("images/") for n in archive.namelist())
            assert not errors, errors
        finally:
            browser.close()


def test_assistant_direct_creation_and_replay_on_bound_service(assistant_app, tmp_path, monkeypatch):
    """Use ordinary client arguments. Only the temporary application's local port may be contacted."""
    from urllib.parse import urlsplit
    from PIL import Image
    import urllib.request

    url, config = assistant_app
    root = config.parents[2] / "临时 MathBank"
    monkeypatch.setenv("MATHBANK_PORT", str(urlsplit(url).port))
    monkeypatch.setenv("MATHBANK_HOST", "127.0.0.1")
    entry = {"command": os.environ.get("MATHBANK_TEST_PYTHON", os.sys.executable),
             "args": ["-IBu", str(root / "scripts/mathbank_mcp.py")]}
    token = (root / ".system_generated/local_token").read_text().strip()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    data = io.BytesIO()
    Image.new("RGB", (120, 90), "navy").save(data, format="PNG")
    req = urllib.request.Request(url + "/api/settings/assistant/material", data=data.getvalue(),
                                 headers={"Origin": url, "X-Local-Token": token, "X-Material-Type": "png",
                                          "Content-Type": "application/octet-stream"})
    with opener.open(req, timeout=5) as response:
        material = json.load(response)["id"]

    def client(tool, **kw):
        return rpc(entry, tool, **kw)["structuredContent"]

    catalog = client("get_import_catalog", compulsory="必修一")["curriculum"]
    chapter = next(c for c in catalog["必修一"] if "函数的概念" in c)
    point = client("search_knowledge_points", query="单调性")["items"][0]["code"]
    row = dict(content="求函数 $g(x)=x^2+1$ 的最小值。[[图1]]", answer_markdown="最小值为 $1$。",
               question_type="detailed_answer", difficulty="normal", source="测试资料", review="助手补解",
               category_compulsory="必修一", category_chapter=chapter,
               knowledge_points=[{"code": point, "role": "auxiliary"}],
               figures=[{"page": 1, "box": [0, 0, 500, 1000]}])
    key = client("submit_questions", title="直接新增", questions=[row], material_id=material)["batch_id"]
    preview = client("preview_import", batch_id=key)
    assert preview["ready_numbers"] == [1] and client("get_statistics")["total"] == 0
    receipt = client("commit_import", batch_id=key, preview_token=preview["preview_token"])
    assert receipt["status"] == "saved" and receipt["created_count"] == 1
    assert list((root / "data_backup/incremental").rglob(receipt["recovery_point"]))
    question, = receipt["receipts"]
    assert question["seq_num"] == 1 and not question["deleted"]
    # Lose the display receipt, then replay the original call. The database remains authoritative.
    (root / ".system_generated/assistant/batches" / key / "0.saved").unlink()
    assert client("get_submission_status", batch_id=key)["receipts"] == [question]
    assert client("submit_questions", title="直接新增", questions=[row], material_id=material)["status"] == "saved"
    def review_request(action):
        body = {"action": action, "kind": "batches"}
        if action == "review":
            body["id"] = key
        return urllib.request.Request(url + "/api/settings/assistant/workspace", data=json.dumps(body).encode(),
                                      headers={"Origin": url, "X-Local-Token": token, "Content-Type": "application/json"})

    with opener.open(review_request("list"), timeout=5) as response:
        summary, = json.load(response)["items"]
        assert summary["saved"] == 1 and summary["status"] == "saved"
    try:
        opener.open(review_request("review"), timeout=5)
    except urllib.error.HTTPError as error:
        assert error.code == 400 and "均已收到保存回执" in json.loads(error.read())["detail"]
    else:
        raise AssertionError("A missing display file reopened a formally imported question")
    repeated = client("commit_import", batch_id=key, preview_token=preview["preview_token"])
    assert repeated["created_count"] == 0 and repeated["receipts"] == [question]
    assert client("get_statistics")["total"] == 1
    item, = client("get_questions", ids=[question["id"]])["items"]
    assert item["source"] == row["source"] and item["review"] == row["review"]
    assert item["category_chapter"] == chapter and len(item["curriculum_mappings"]) == 1
    assert item["knowledge_points"][0]["status"] == "suggested"
    assert item["assets"][0]["width"] == 60 and "/tmp/" not in item["content"]
    other = client("submit_questions", title="第二批", questions=[row], material_id=material)["batch_id"]
    checks = client("preview_import", batch_id=other)
    assert "preview_token" not in checks and checks["blocked"][0]["existing_seq_nums"] == [1]
    assert "/api/ai/" not in (root / "server.log").read_text(encoding="utf-8", errors="replace")


def test_bad_format_feedback_is_not_teacher_review_and_image_options_render(assistant_app, tmp_path, monkeypatch):
    from urllib.parse import urlsplit
    import urllib.request

    from PIL import Image
    from playwright.sync_api import sync_playwright, expect

    url, _ = assistant_app
    root = tmp_path / "临时 MathBank"
    monkeypatch.setenv("MATHBANK_PORT", str(urlsplit(url).port))
    monkeypatch.setenv("MATHBANK_HOST", "127.0.0.1")
    entry = {"command": os.environ.get("MATHBANK_TEST_PYTHON", os.sys.executable),
             "args": ["-IBu", str(root / "scripts/mathbank_mcp.py")]}
    image = io.BytesIO()
    Image.new("RGB", (128, 48), "navy").save(image, format="PNG")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url + "/api/settings/assistant/material", data=image.getvalue(), headers={
        "Origin": url, "X-Local-Token": (root / ".system_generated/local_token").read_text().strip(),
        "X-Material-Type": "png", "Content-Type": "application/octet-stream"})
    with opener.open(req, timeout=5) as response:
        material = json.load(response)["id"]
    book, chapters = next(iter(rpc(entry, "get_import_catalog")["structuredContent"]["curriculum"].items()))
    base = dict(question_type="single_choice", difficulty="normal", category_compulsory=book,
                category_chapter=chapters[0])
    rows = [dict(base, content="选择最小值。\nA. $1$\nB. $2$"),
            dict(base, content=r"选图。\begin{choices}\item [[图1]]\item [[图2]]\end{choices}",
                 figures=[{"box": [0, 0, 500, 1000]}, {"box": [500, 0, 1000, 1000]}])]
    draft = rpc(entry, "submit_questions", questions=rows, material_id=material)["structuredContent"]
    assert [issue["number"] for issue in draft["format_issues"]] == [1]
    with sync_playwright() as pw:
        browser = getattr(pw, os.environ.get("MATHBANK_TEST_ENGINE", "chromium")).launch(
            executable_path=os.environ.get("MATHBANK_TEST_BROWSER_PATH"))
        try:
            page = browser.new_page()
            page.set_default_timeout(12000)
            page.route("**/api/version/check-update", lambda r: r.fulfill(json={"has_update": False}))
            page.goto(url)
            page.locator("#appNavImport").click()
            page.locator("#assistantImportPanel summary").click()
            page.locator("#assistantBatches button").first.click()
            invalid, valid = page.locator("#parsed-card-0"), page.locator("#parsed-card-1")
            expect(invalid.locator(".mb-assistant-review p")).to_be_visible()
            expect(invalid.locator(".mb-assistant-review p")).to_contain_text(r"\begin{choices}")
            expect(invalid.locator(".mb-assistant-review textarea")).to_have_value("")
            expect(invalid.locator(".card-select-checkbox")).not_to_be_checked()
            expect(valid.locator(".card-select-checkbox")).to_be_checked()
            expect(valid.locator(".card-content-preview .choices-item img")).to_have_count(2)
        finally:
            browser.close()


def test_plan_to_editable_cart_history_and_no_silent_writes(assistant_app, tmp_path, monkeypatch):
    """Plan and stage in different stdio sessions, adopt through real controls, then save once."""
    from urllib.parse import urlsplit
    from playwright.sync_api import sync_playwright, expect

    url, _ = assistant_app
    root = tmp_path / "临时 MathBank"
    monkeypatch.setenv("MATHBANK_PORT", str(urlsplit(url).port))
    monkeypatch.setenv("MATHBANK_HOST", "127.0.0.1")
    entry = {"command": os.environ.get("MATHBANK_TEST_PYTHON", os.sys.executable),
             "args": ["-IBu", str(root / "scripts/mathbank_mcp.py")]}

    def tool(name, **arguments):
        return rpc(entry, name, **arguments)["structuredContent"]

    chapter = next(c for c in tool("get_import_catalog", compulsory="必修一")["curriculum"]["必修一"]
                   if "函数的概念" in c)
    rows = [dict(content=content, answer_markdown=answer, question_type=kind, source="课堂自编",
                 difficulty="normal", category_compulsory="必修一", category_chapter=chapter)
            for content, answer, kind in [
                (r"求函数 $f(x)=x^2-4x+1$ 的最小值。", r"配方得 $(x-2)^2-3$，最小值为 $-3$。", "detailed_answer"),
                (r"函数 $g(x)=2x+1$ 在 $x=1$ 处的函数值为\fillin。", "$3$", "fill_in_blank"),
                (r"求函数 $y=\sqrt{x-3}$ 的定义域。", r"$[3,+\infty)$", "detailed_answer"),
            ]]
    batch = tool("submit_questions", title="课堂自编题", questions=rows)["batch_id"]
    preview = tool("preview_import", batch_id=batch)
    assert preview["ready_numbers"] == [1, 2, 3]
    receipt = tool("commit_import", batch_id=batch, preview_token=preview["preview_token"])
    assert receipt["created_count"] == 3
    first, second, third = [item["id"] for item in receipt["receipts"]]
    result = tool("plan_paper", seed="测试", groups=[
        dict(qtype="detailed_answer", count=1, query="最小值", score=10),
        dict(qtype="fill_in_blank", count=1, score=5)])
    draft = tool("stage_paper", title="函数随堂练习", **result["selection"], solution_space_lines=[4, 0])
    assert tool("get_paper", draft_id=draft["draft_id"])["items"][0]["id"] == second
    assert tool("get_statistics", used_in_papers=True)["total"] == 0
    with sync_playwright() as pw:
        browser = getattr(pw, os.environ.get("MATHBANK_TEST_ENGINE", "chromium")).launch(
            executable_path=os.environ.get("MATHBANK_TEST_BROWSER_PATH"))
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 960})
            bad_requests, errors = [], []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.set_default_timeout(12000)

            def restrict(route):
                link = route.request.url
                if link.endswith("/api/version/check-update"):
                    return route.fulfill(json={"has_update": False})
                if not link.startswith(url + "/") or "/api/ai/" in link:
                    bad_requests.append(link)
                    return route.abort()
                route.continue_()

            page.route("**/*", restrict)
            page.goto(url)
            page.locator("#appNavSettings").click()
            page.locator("#btn-settings-assistant").click()
            expect(page.locator("#assistantState")).to_have_text("未配置")
            page.evaluate("""Object.defineProperty(navigator, 'clipboard', {value: {
                writeText: async text => {window.queryText = text}
            }})""")
            page.locator("#assistantExampleKind").select_option("follow_up_quiz")
            page.locator('[data-copy="assistantExample"]').click()
            assert "避开原卷" in page.evaluate("window.queryText")
            page.keyboard.press("Escape")
            page.locator("#appNavRecords").click()
            load = page.locator("#assistantPaperLoad")
            panel = page.locator("#assistantPaperDrafts")
            expect(load).to_be_visible()
            expect(page.locator("#assistantPaperSelect")).to_have_value(draft["draft_id"])
            expect(page.locator("#savedPaperTotalCount")).to_have_text("0")
            for width in (375, 768, 1440):
                page.set_viewport_size(dict(width=width, height=900))
                assert panel.evaluate("e => e.scrollWidth <= e.clientWidth + 1")
                assert load.bounding_box()["width"] >= 60
            page.once("dialog", lambda d: d.dismiss())
            load.click()
            expect(load).to_be_enabled()
            assert page.evaluate("PaperStore.cart") == []
            # A late reply must not replace a freshly edited draft or navigate away.
            def edit_during_read(route):
                assert route.request.post_data_json["action"] == "review"
                response = route.fetch()
                page.evaluate("PaperStore.meta.title = '刚编辑的卷名'")
                route.fulfill(response=response)

            page.route("**/api/settings/assistant/workspace", edit_during_read, times=1)
            load.click()
            expect(load).to_be_enabled()
            assert page.evaluate("PaperStore.cart") == [] and page.evaluate("PaperStore.meta.title") == "刚编辑的卷名"
            expect(page.locator("body")).to_have_attribute("data-workspace", "records")
            page.once("dialog", lambda d: d.accept())
            load.click()
            expect(page.locator("body")).to_have_attribute("data-workspace", "paper")
            expected = [{"id": second, "score": 5, "solution_space_lines": 0},
                        {"id": first, "score": 10, "solution_space_lines": 4}]
            assert page.evaluate("PaperStore.cart") == expected
            assert page.evaluate("PaperStore.meta.title") == "函数随堂练习"
            assert tool("search_papers")["total"] == 0
            save = page.locator('button[onclick="savePaperToDb()"]').first
            expect(save).to_be_enabled()
            with page.expect_response("**/api/paper/save") as saving:
                save.click()
            assert saving.value.json()["status"] == "success"
            prior, = tool("search_papers", query="随堂")["items"]
            assert prior["question_count"] == 2 and prior["total_score"] == 15
            assert tool("get_paper", draft_id=draft["draft_id"])["total_score"] == 15
            assert tool("get_paper", paper_id=prior["paper_id"])["items"][1]["id"] == first
            alternate = tool("plan_paper", exclude_paper_ids=[prior["paper_id"]], groups=[dict(count=1)])
            assert alternate["selection"]["ids"] == [third]
            another = tool("stage_paper", title="课后巩固", ids=[second, third], scores=[20, 12])
            page.locator("#appNavRecords").click()
            expect(page.locator("#assistantPaperSelect")).to_have_value(another["draft_id"])
            page.once("dialog", lambda d: d.accept())
            load.click()
            expect(page.locator("body")).to_have_attribute("data-workspace", "paper")
            assert page.evaluate("PaperStore.meta.title") == "函数随堂练习"
            assert page.evaluate("PaperStore.cart") == expected + [{"id": third, "score": 12}]
            page.locator("#appNavRecords").click()
            expect(load).to_be_visible()
            page.once("dialog", lambda d: d.accept())
            page.locator("#assistantPaperRemove").click()
            expect(page.locator("#assistantPaperSelect")).to_have_value(draft["draft_id"])
            assert page.evaluate("JSON.parse(localStorage.getItem('mathbank_paper_cart'))") == expected + [
                {"id": third, "score": 12}]
            assert tool("search_papers")["total"] == 1 and tool("get_statistics", used_in_papers=True)["total"] == 2
            assert not errors and not bad_requests
        finally:
            browser.close()


def test_cart_from_web_and_teacher_correction_undo(assistant_app, tmp_path, monkeypatch):
    """Real stdio, private staged files, teacher review and verified pre-change snapshots."""
    from urllib.parse import urlsplit
    from playwright.sync_api import sync_playwright, expect
    import re

    url, _ = assistant_app
    root = tmp_path / "临时 MathBank"
    monkeypatch.setenv("MATHBANK_PORT", str(urlsplit(url).port))
    monkeypatch.setenv("MATHBANK_HOST", "127.0.0.1")
    entry = {"command": os.environ.get("MATHBANK_TEST_PYTHON", os.sys.executable),
             "args": ["-IBu", str(root / "scripts/mathbank_mcp.py")]}

    def tool(name, **arguments):
        return rpc(entry, name, **arguments)["structuredContent"]

    chapter = next(c for c in tool("get_import_catalog", compulsory="必修一")["curriculum"]["必修一"]
                   if "函数的概念" in c)
    point = tool("search_knowledge_points", query="单调性")["items"][0]["code"]
    rows = [dict(content=content, answer_markdown=answer, question_type=kind, source="课堂自编",
                 category_compulsory="必修一", category_chapter=chapter, difficulty="normal",
                 knowledge_points=[{"code": point, "role": "main"}] if i == 1 else [])
            for i, (content, answer, kind) in enumerate([
                (r"求函数 $f(x)=x^2-4x+1$ 的最小值。", r"配方得 $(x-2)^2-3$，最小值为 $3$。", "detailed_answer"),
                (r"函数 $g(x)=2x+1$ 在 $[0,2]$ 上的最大值是\fillin。", "$5$", "fill_in_blank"),
            ])]
    key = tool("submit_questions", title="公式校订示例", questions=rows)["batch_id"]
    ready = tool("preview_import", batch_id=key)
    assert ready["ready_numbers"] == [1,2]
    response = tool("commit_import", batch_id=key, preview_token=ready["preview_token"])
    assert response["created_count"] == 2
    original = tool("get_questions", seq_nums=[1, 2])["items"]
    first, second = [q["id"] for q in original]
    tool("stage_paper", ids=[first, second], title="函数随堂练习", scores=[10, 5])
    with sync_playwright() as pw:
        browser = getattr(pw, os.environ.get("MATHBANK_TEST_ENGINE", "chromium")).launch(
            executable_path=os.environ.get("MATHBANK_TEST_BROWSER_PATH"))
        try:
            page = browser.new_page(viewport={"width":1440,"height":960})
            errors, forbidden = [], []
            page.set_default_timeout(12000)
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            def restrict(route):
                link = route.request.url
                if link.endswith("/api/version/check-update"):
                    return route.fulfill(json={"has_update": False})
                if not link.startswith(url + "/") or "/api/ai/" in link:
                    forbidden.append(link)
                    return route.abort()
                route.continue_()
            page.route("**/*",restrict)
            page.goto(url)
            page.evaluate("""Object.defineProperty(navigator, 'clipboard', {value: {
                writeText: async text => {window.reviewCopy = text}
            }})""")
            page.locator("#appNavRecords").click()
            page.once("dialog", lambda d: d.accept())
            page.locator("#assistantPaperLoad").click()
            expect(page.locator("body")).to_have_attribute("data-workspace", "paper")
            edit = page.locator(f'.paper-q-item[data-qid="{first}"] [data-paper-question-edit]').first
            edit.focus()
            edit.press("Enter")
            override = "求函数 $f(x)=x^2-4x+1$ 在 $[3,5]$ 上的最小值。"
            page.locator("#paperQuestionContent").fill(override)
            page.locator('#paperQuestionForm button[type="submit"]').click()
            old_cart = page.evaluate("PaperStore.cart")
            page.locator('#assistantShareCart').click()
            dialog = page.locator('#assistantReviewDialog')
            expect(dialog).to_be_visible()
            page.locator('#assistantCartCreate').click()
            copy = page.locator('[id^=assistantCartCopy-]').first
            expect(copy).to_be_visible()
            copy.click()
            text = page.evaluate('window.reviewCopy')
            share = re.search(r'[0-9a-f]{32}', text)[0]
            assert "get_shared_cart" in text and "只给复核意见" in text
            actual = tool("get_shared_cart",cart_id=share)
            assert actual["summary"]["overridden_positions"] == [2]
            assert actual["summary"]["missing_main_positions"] == [2]
            assert actual["summary"]["point_counts"][0]["code"] == point
            assert actual["total_score"] == 15 and actual["total"] == 2
            assert [i["id"] for i in actual["items"]] == [second,first]
            assert actual["items"][1]["content"] == override and actual["items"][1]["paper_number"] == 2
            assert "配方" not in str(actual)
            assert tool("search_papers")["total"] == 0
            page.once("dialog", lambda d: d.accept())
            page.locator('[id^=assistantCartRevoke-]').first.click()
            expect(copy).to_have_count(0)
            page.keyboard.press('Escape')
            expect(dialog).to_have_count(0)
            assert old_cart == page.evaluate("PaperStore.cart")
            assert not (root / ".system_generated/assistant/carts" / share).exists()
            patch = [dict(id=q["id"], revision_sha256=q["revision_sha256"], reason=why, changes=changes)
                     for q, why, changes in [
                         (original[0], "配方后的常数是 −3，答案漏了负号。", {"answer_markdown":r"配方得 $(x-2)^2-3$，最小值为 $-3$。"}),
                         (original[1], "补充最大值取到的位置。", {"answer_markdown":r"函数在 $[0,2]$ 上递增，所以最大值为 $g(2)=5$。"})]]
            proposed = tool('propose_corrections',title="函数练习 · 答案与解析",items=patch)
            proposal_id = proposed["proposal_id"]
            assert proposed["counts"] == {"pending":2}
            assert tool("get_questions",seq_nums=[1,2])["items"] == original
            page.locator('#appNavSettings').click()
            page.locator('#btn-settings-assistant').click()
            page.locator('#assistantOpenCorrections').click()
            expect(dialog.locator('.mb-review-item')).to_have_count(2)
            apply = page.locator('#assistantCorrectionApply')
            undo = page.locator('#assistantCorrectionUndo')
            first_card = page.locator('[data-correction="1"]')
            expect(apply).to_be_disabled()
            expect(first_card.locator('mark').last).to_have_text('-')
            first_card.get_by_text('查看排版').click()
            assert first_card.locator('.mb-diff-math .katex').count() >= 4
            first_card.locator('input[type="checkbox"]').check()
            expect(apply).to_be_enabled()
            for width in (375,768,1440):
                page.set_viewport_size({"width":width,"height":960})
                assert dialog.evaluate("""d => [d.querySelector('.mb-review-window'),d.querySelector('.mb-review-list'),
                      ...d.querySelectorAll('.mb-diff-side')].every(e=>e.scrollWidth<=e.clientWidth+1)""")
            page.once("dialog", lambda d: d.dismiss())
            apply.click()
            assert tool('get_correction_status',proposal_id=proposal_id)['counts'] == {"pending":2}
            page.once("dialog", lambda d: d.accept())
            with page.expect_response(lambda r: r.url.endswith('/assistant/corrections') and
                                      r.request.post_data_json['action']=='apply') as saved:
                apply.click()
            data = saved.value.json()
            assert saved.value.status == 200, data
            assert list((root/"data_backup/incremental").rglob(data["recovery_point"]))
            expect(first_card.locator('.mb-review-badge')).to_have_text('已应用')
            changed = tool('get_questions',seq_nums=[1,2])['items']
            assert changed[0]['answer_markdown'] == patch[0]['changes']['answer_markdown']
            assert changed[0]['content'] == rows[0]['content'] and changed[1] == original[1]
            assert old_cart == page.evaluate("PaperStore.cart")
            assert tool('get_correction_status',proposal_id=proposal_id)['counts'] == {"applied":1,"pending":1}
            first_card.locator('input[type="checkbox"]').check()
            expect(apply).to_be_disabled()
            expect(undo).to_be_enabled()
            expect(page.locator('[data-correction="2"] input')).to_be_disabled()
            page.once("dialog", lambda d: d.accept())
            with page.expect_response(lambda r: r.url.endswith('/assistant/corrections') and
                                      r.request.post_data_json['action']=='undo') as restored:
                undo.click()
            receipt = restored.value.json()
            assert restored.value.status == 200,receipt
            assert list((root/"data_backup/incremental").rglob(receipt['recovery_point']))
            assert receipt["recovery_scope"] == data["recovery_scope"] == "daily"
            assert receipt["recovery_point"] == data["recovery_point"]
            expect(first_card.locator('.mb-review-badge')).to_have_text('已撤回')
            assert tool('get_questions',seq_nums=[1,2])['items'] == original
            page.keyboard.press('Escape')
            expect(page.locator('#settingsModal')).to_be_visible()
            expect(dialog).to_have_count(0)
            page.keyboard.press('Escape')
            expect(page.locator('#settingsModal')).to_be_hidden()
            assert old_cart == page.evaluate("PaperStore.cart")
            assert not errors and not forbidden,(errors,forbidden)
        finally:
            browser.close()

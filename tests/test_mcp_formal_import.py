"""Failure injection against real validation, SQLite transactions and disposable images."""
import io
import json
import threading
from types import SimpleNamespace

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from mathbank import mcp_workspace as ws, mcp_import_api as api
from mathbank.curriculums import build_default_metadata
from mathbank.database import (
    Base, DocumentImportReceipt, Question, QuestionCurriculum, QuestionFingerprint, get_db,
)
from mathbank.mcp_materials import create_material
from mathbank.question_write_assets import QuestionWriteAssets
from mathbank.server_control import LocalServerControl
from test_mcp_tools import call, ok


@pytest.fixture
def formal(tmp_path, monkeypatch):
    root = tmp_path / "unrelated directory"
    root.mkdir()
    uploads = root / "static/uploads"
    (uploads / "tmp").mkdir(parents=True)
    monkeypatch.setattr(ws, "MCP_WORKSPACE_DIR", root / ".system_generated/assistant")
    database = root / "disposable.sqlite"
    engine = create_engine("sqlite:///" + database.as_posix(), connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    env = SimpleNamespace(metadata=build_default_metadata(), backups=[], exports=[], sessions=sessions,
                          library=(database, uploads), root=root, uploads=uploads)
    lock = threading.Lock()

    def use_db():
        with sessions() as session:
            yield session

    def validate(code):
        if code != "A":
            raise HTTPException(409, "changed")

    settings = SimpleNamespace(write_lock=lock, get_active_version_code=lambda: "A",
                               get_metadata=lambda: env.metadata, require_expected_curriculum_version=validate)

    def backup():
        env.backups.append("backup")
        return root / "verified-point"

    service = SimpleNamespace(database_path=database, uploads_dir=uploads, backup=backup,
                              schedule_database_export=lambda tasks, operation: env.exports.append(operation))
    env.service = service
    monkeypatch.setattr(api, "backup_asset_warnings", lambda snapshot: [])
    app = FastAPI()
    control = LocalServerControl(state_dir=root / ".system_generated", engine=engine)
    app.middleware("http")(control.security_and_heartbeat_middleware)
    app.include_router(api.create_mcp_import_router(
        settings=settings, service=service,
        get_assets=lambda: QuestionWriteAssets(uploads, "static/uploads", uploads / "tmp"),
        instance_id=control.instance_id,
    ))
    from mathbank import mcp_review_api
    monkeypatch.setattr(mcp_review_api, "backup_asset_warnings", lambda snapshot: [])
    app.include_router(mcp_review_api.create_mcp_review_router(
        settings=settings, service=service,
        get_assets=lambda: QuestionWriteAssets(uploads, "static/uploads", uploads / "tmp"),
        instance_id=control.instance_id,
    ))
    app.dependency_overrides[get_db] = use_db
    url = "http://127.0.0.1:8001"
    headers = {"Origin": url, "X-Local-Token": control.token, "X-MathBank-Launch-ID": control.instance_id}
    book = next(iter(env.metadata["curriculum"]))
    chapter = next(iter(env.metadata["curriculum"][book]))
    env.q = dict(content="已知集合 $A=\\{1,2\\}$，求集合 $A$ 的子集个数。", source="原创练习",
                 answer_markdown="共有 $4$ 个子集。", category_compulsory=book, category_chapter=chapter,
                 question_type="detailed_answer", difficulty="normal")
    env.other = dict(env.q, content="函数 $f(x)=x^2-2x$ 在实数集上的最小值是多少？", answer_markdown="最小值为 $-1$。")

    def submit(*items, **kwargs):
        return ok(env.library, "submit_questions", questions=list(items), **kwargs)["batch_id"]

    env.submit = submit
    with TestClient(app, base_url=url, headers=headers, client=("127.0.0.1", 8432)) as client:
        def post(key, token=None, *, status=200, extra=None, auth=None):
            payload = {"batch_id": key, **(extra or {})}
            if token:
                payload["preview_token"] = token
            resp = client.post("/api/settings/assistant/import", json=payload, headers=auth)
            assert resp.status_code == status, resp.text
            assert control.token not in resp.text and str(tmp_path) not in resp.text
            return resp.json()

        env.post = post
        env.client = client
        yield env
    engine.dispose()


def _counts(env):
    with env.sessions() as session:
        return [session.query(t).count() for t in (Question, QuestionCurriculum, QuestionFingerprint, DocumentImportReceipt)]


def test_automatic_import_preview_stale_replay_and_no_automatic_override(formal):
    env = formal
    key = env.submit(env.q, env.other)
    before = env.post(key)
    assert before["ready_numbers"] == [1, 2] and not env.backups and not env.exports
    assert _counts(env) == [0] * 4
    env.post(key, before["preview_token"], auth={"X-MathBank-Launch-ID": "0" * 32}, status=403)
    env.post(key, before["preview_token"], auth={"X-Local-Token": "invalid"}, status=403)
    env.post(key, before["preview_token"], auth={"Origin": "https://example.org"}, status=403)
    env.post(key, "f" * 64, status=409)
    env.post(key, before["preview_token"], extra={"duplicate_override": "independent"}, status=422)
    assert not env.backups and _counts(env) == [0] * 4
    saved = env.post(key, before["preview_token"])
    assert saved["created_count"] == 2 and saved["status"] == "saved"
    assert _counts(env) == [2] * 4
    assert env.backups == ["backup"] and env.exports == ["mcp_import"]
    again = env.post(key, before["preview_token"])
    assert again["receipts"] == saved["receipts"] and again["created_count"] == 0
    assert _counts(env) == [2] * 4 and len(env.backups) == 1
    with env.sessions() as session:
        session.delete(session.get(Question, saved["receipts"][0]["id"]))
        session.commit()
    after = env.post(key, before["preview_token"])
    assert after["created_count"] == 0 and after["receipts"][0]["deleted"]


def test_partial_duplicate_and_missing_classification_stay_pending(formal):
    env = formal
    key = env.submit(env.q)
    env.post(key, env.post(key)["preview_token"])
    mixed = env.submit(env.q, env.other, {"content": "另有一道题尚未分类。"})
    preview = env.post(mixed)
    assert preview["ready_numbers"] == [2]
    assert [r["number"] for r in preview["blocked"]] == [1, 3]
    assert preview["blocked"][0]["existing_seq_nums"] == [1]
    saved = env.post(mixed, preview["preview_token"])
    assert saved["created_count"] == 1 and saved["remaining"] == 2 and saved["status"] == "partial"
    assert [i["number"] for i in saved["receipts"]] == [2]
    again = env.post(mixed, preview["preview_token"])
    assert again["created_count"] == 0 and _counts(env) == [2] * 4


def test_bad_format_stays_editable_and_only_corrected_cards_are_resubmitted(formal):
    env = formal
    choice = dict(env.q, question_type="single_choice", content="选出偶数。\nA. 1\nB. 2\nC. 3\nD. 5")
    empty = dict(env.q, question_type="multi_choice",
                 content=r"选出质数。\begin{choices}\item $2$\item \item $5$\end{choices}")
    blank = dict(env.q, question_type="fill_in_blank", content="两角之和为多少度？____。")
    bad_ref = dict(env.q, content="求圆的面积。[[图2]]")
    rows = [choice, env.other, empty, blank, bad_ref]
    draft = ok(env.library, "submit_questions", questions=rows)
    key = draft["batch_id"]
    assert [issue["number"] for issue in draft["format_issues"]] == [1, 3, 4, 5]
    assert env.submit(*rows) == key
    preview = env.post(key)
    assert preview["ready_numbers"] == [2] and _counts(env) == [0] * 4
    assert [row["number"] for row in preview["blocked"]] == [1, 3, 4, 5]
    for row, keyword in zip(preview["blocked"], ["choices", "第 2 个选项", r"\fillin", "[[图1]]"]):
        assert keyword in row["reason"]
    saved = env.post(key, preview["preview_token"])
    assert saved["status"] == "partial" and saved["created_count"] == 1 and saved["remaining"] == 4
    assert saved["receipts"][0]["number"] == 2
    assert env.post(key, preview["preview_token"])["created_count"] == 0
    assert "preview_token" not in env.post(key)
    status = ok(env.library, "get_submission_status", batch_id=key)
    assert status["format_issues"] == draft["format_issues"]
    assert _counts(env) == [1] * 4 and len(env.backups) == 1
    fixed = dict(choice, content=r"选出偶数。\begin{choices}\item $1$\item $2$\item $3$\item $5$\end{choices}")
    corrected = env.submit(fixed)
    assert corrected != key
    written = env.post(corrected, env.post(corrected)["preview_token"])
    assert written["created_count"] == 1 and _counts(env) == [2] * 4
    with env.sessions() as db:
        qid = written["receipts"][0]["id"]
        assert db.get(Question, qid).content == fixed["content"]
        assert db.query(QuestionFingerprint).filter_by(question_id=qid).one().choice_count == 4


def test_preflight_rechecks_before_commit_and_excludes_invalid_batch_matches(formal, monkeypatch):
    env = formal
    key = env.submit(dict(env.q, question_type="fill_in_blank"), env.q)
    check = env.post(key)
    assert check["ready_numbers"] == [2] and check["blocked"][0]["number"] == 1
    from mathbank import mcp_workspace_api
    monkeypatch.setattr(mcp_workspace_api, "format_issue", lambda row: "格式需重新核对")
    rejected = env.post(key, check["preview_token"])
    assert not rejected["ready_numbers"] and rejected["created_count"] == 0
    assert _counts(env) == [0] * 4 and not env.backups


def test_mcp_image_options_and_bad_references_are_isolated(formal):
    env = formal
    buf = io.BytesIO()
    Image.new("RGB", (40, 24), "green").save(buf, format="PNG")
    material = create_material(buf.getvalue(), "png", "测试图片")
    figures = [{"page": 1, "box": box} for box in ([0, 0, 450, 1000], [500, 0, 1000, 1000])]
    row = dict(env.q, question_type="multi_choice", figures=figures,
               content=r"选出符合条件的图。\begin{choices}\item [[图1]]\item [[图2]]\end{choices}")
    key = env.submit(row, dict(row, content="缺少第二张图。[[图1]]"),
                     dict(row, content="图号越界。[[图3]]"), material_id=material["id"])
    check = env.post(key)
    assert check["ready_numbers"] == [1]
    assert [r["number"] for r in check["blocked"]] == [2, 3]
    assert env.post(key, check["preview_token"])["created_count"] == 1
    with env.sessions() as db:
        text = db.query(Question).one().content
        assert text.count(r"\item ![配图](/static/uploads/") == 2
        assert "[[图" not in text and "/tmp/" not in text
    assert not list((env.uploads / "tmp").iterdir()) and len(list(env.uploads.glob("*.png"))) == 2


def test_mcp_pdf_vector_survives_preflight_and_formal_promotion(formal):
    import base64
    import pymupdf
    from mathbank.vector_figures import file_vector
    env = formal
    with pymupdf.open() as doc:
        page = doc.new_page(width=300, height=240)
        page.draw_polyline([(55, 160), (110, 70), (190, 160), (55, 160)])
        page.insert_text((107, 65), "A")
        material = create_material(doc.tobytes(), "pdf", "线图")["id"]
    ref, = ok(env.library, "read_import_material", material_id=material)["vector_candidates"]
    key = env.submit(dict(env.q, answer_markdown="参考图 [[图1]]", figures=[{"box": ref["box"]}]),
                     material_id=material)
    staged = file_vector(ws.folder("batches", key) / "0-1.png")
    assert staged and b"<use" in staged
    ws.remove("materials", material)
    check = env.post(key)
    assert check["ready_numbers"] == [1]
    assert env.post(key, check["preview_token"])["created_count"] == 1
    asset, = env.uploads.glob("*.png")
    assert file_vector(asset) == staged
    assert not list((env.uploads / "tmp").iterdir())
    with env.sessions() as db:
        assert asset.name in db.query(Question).one().answer_markdown
    assert call(env.library, "get_question_images", seq_num=1, prefer_svg=True)["isError"]
    result = call(env.library, "get_question_images", seq_num=1, role="answer", prefer_svg=True)
    assert result["content"][1]["mimeType"] == "image/svg+xml"
    assert base64.b64decode(result["content"][1]["data"]) == staged
    asset.write_bytes(asset.read_bytes() + b"PRIVATE_TRAILER")
    result = call(env.library, "get_question_images", seq_num=1, role="answer", prefer_svg=True)
    assert result["content"][1]["mimeType"] == "image/png"
    assert b"PRIVATE_TRAILER" not in base64.b64decode(result["content"][1]["data"])


def test_in_batch_duplicates_block_both_and_changed_database_requires_new_preview(formal):
    env = formal
    repeated = env.submit(env.q, env.q)
    check = env.post(repeated)
    assert "preview_token" not in check and len(check["blocked"]) == 2
    assert check["blocked"][0]["same_batch_numbers"] == [2]
    key = env.submit(env.q, env.other)
    first = env.post(key)
    separate = env.submit(env.q)
    env.post(separate, env.post(separate)["preview_token"])
    env.post(key, first["preview_token"], status=409)
    assert _counts(env) == [1] * 4 and len(env.backups) == 1


def test_bad_backup_and_edited_batch_never_write(formal, monkeypatch):
    env = formal
    key = env.submit(env.q)
    token = env.post(key)["preview_token"]

    def broken():
        raise OSError("unwritable")

    monkeypatch.setattr(env.service, "backup", broken)
    assert "备份" in env.post(key, token, status=409)["detail"]
    manifest = ws.folder("batches", key) / "record.json"
    data = json.loads(manifest.read_bytes())
    data["questions"][0]["source"] = "edited externally"
    manifest.write_bytes(ws.encode(data))
    assert "变动" in env.post(key, token, status=409)["detail"]
    assert not env.exports and not ws.saved_indices(key) and _counts(env) == [0] * 4


def test_second_question_failure_rolls_back_first_question_and_image(formal, monkeypatch):
    env = formal
    b = io.BytesIO()
    Image.new("RGB", (18, 16), "navy").save(b, format="PNG")
    img = create_material(b.getvalue(), "png", "图形")
    first = dict(env.q, content=env.q["content"] + "[[图1]]", figures=[{"page": 1}])
    key = env.submit(first, env.other, material_id=img["id"])
    token = env.post(key)["preview_token"]
    original = api.stage_question_creation

    def fail_second(db, **values):
        if values["content"] == env.other["content"]:
            assert list(env.uploads.glob("*.png"))
            raise ValueError("simulated failure in second creation")
        return original(db, **values)

    monkeypatch.setattr(api, "stage_question_creation", fail_second)
    env.post(key, token, status=503)
    assert _counts(env) == [0] * 4
    assert not list(env.uploads.rglob("*.png")) and not ws.saved_indices(key) and not env.exports
    monkeypatch.setattr(api, "stage_question_creation", original)
    assert env.post(key, token)["created_count"] == 2
    assert _counts(env) == [2] * 4 and len(list(env.uploads.glob("*.png"))) == 1


def test_post_commit_display_and_export_failure_cannot_revert_writes(formal, monkeypatch):
    env = formal
    key = env.submit(env.q)
    preview = env.post(key)

    def fail(*args, **kwargs):
        raise RuntimeError("post commit")

    monkeypatch.setattr(env.service, "schedule_database_export", fail)
    monkeypatch.setattr(api, "_receipt", fail)
    result = env.post(key, preview["preview_token"])
    assert result["created_count"] == 1 and result["warning"]
    status = ok(env.library, "get_submission_status", batch_id=key)
    assert status["status"] == "saved" and len(status["receipts"]) == 1
    retry = ok(env.library, "submit_questions", questions=[env.q])
    assert retry["batch_id"] == key and retry["status"] == "saved"
    assert retry["remaining"] == 0 and retry["receipts"] == status["receipts"]
    assert env.post(key, preview["preview_token"])["created_count"] == 0
    assert _counts(env) == [1] * 4

"""Run with the normal fixtures in an isolated source-only application copy."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from mathbank import paper_export_api
from mathbank.database import Question


def test_no_ai_configuration_still_returns_actionable_local_error(monkeypatch):
    monkeypatch.setattr(paper_export_api, "resolve_text_provider", lambda *_: SimpleNamespace(api_key=""))
    monkeypatch.setattr(paper_export_api, "post_chat_completion", lambda *_a, **_k: pytest.fail("No paid request"))
    tex = "\n".join(["% MathBank-Question-ID: 41", "% MathBank-Question-Number: 2",
        "% MathBank-Field: content", r"求 $\badformula{x}$。", "% MathBank-Question-End"])
    diagnostic = paper_export_api.explain_latex_compile_error(
        "./paper.tex:4: Undefined control sequence.\n<recently read> \\badformula\nl.4 求 $\\badformula", tex)
    assert diagnostic["question_id"] == "41"
    assert diagnostic["question_number"] == "2"
    assert diagnostic["command"] == r"\badformula"
    assert diagnostic["ai_used"] is False
    assert diagnostic["fixes"]


def test_stale_model_configuration_does_not_hide_compiler_error(monkeypatch):
    def fail(*args):
        raise ValueError("unsupported model")
    monkeypatch.setattr(paper_export_api, "resolve_text_provider", fail)
    result = paper_export_api.explain_latex_compile_error("! Missing $ inserted.\nl.1 x_1", "x_1")
    assert result["kind"] == "math_delimiter"
    assert not result["ai_used"]


def test_ai_failure_keeps_local_location_and_fix(monkeypatch):
    monkeypatch.setattr(paper_export_api, "resolve_text_provider", lambda *_: SimpleNamespace(api_key="fake", model_name="test", provider_label="fixture"))
    monkeypatch.setattr(paper_export_api, "apply_model_thinking_policy", lambda payload, **kw: payload)
    request = Mock(side_effect=RuntimeError("offline"))
    monkeypatch.setattr(paper_export_api, "post_chat_completion", request)
    tex = "\n".join(["% MathBank-Question-ID: 41", "% MathBank-Question-Number: 2",
                     "% MathBank-Field: content", "x_1", "% MathBank-Question-End"])
    log = "! Missing $ inserted.\nl.4 x_1"
    local = paper_export_api.build_local_latex_diagnostic(log, tex)
    result = paper_export_api.explain_latex_compile_error(log, tex)
    request.assert_called_once()
    assert result["kind"] == "math_delimiter"
    assert (result["question_id"], result["field"], result["line_number"]) == ("41", "content", 4)
    assert not result["ai_used"]
    assert result["fixes"] == local["fixes"] and result["fixes"]


@pytest.mark.parametrize("target", ["paper", "sheet"])
def test_pdf_failure_identifies_document_and_never_rewrites_source(client, db_session, monkeypatch, target):
    from main import LOCAL_TOKEN

    original = "在△ABC中，∠ACB=90°，填写结论。"
    question = Question(content=original, question_type="detailed_answer")
    db_session.add(question)
    db_session.commit()
    diagnostic = {"summary": "字符无法显示", "kind": "missing_glyph", "location": "第1题",
                  "fixes": [r"请使用 $\triangle ABC$、$\angle ACB$。"], "ai_used": False}
    monkeypatch.setattr(paper_export_api, "compile_tex_to_pdf", lambda *_: (None, "Missing character: There is no 🦄 in font nullfont!"))
    monkeypatch.setattr(paper_export_api, "explain_latex_compile_error", lambda *_: dict(diagnostic))
    reply = client.post("/api/paper/export/pdf", json={"title": "诊断", "paper_type": "exam_19",
        "target": target, "questions": [{"id": question.id}]}, headers={"X-Local-Token": LOCAL_TOKEN})
    assert reply.status_code == 400, reply.text
    assert reply.json()["diagnostic"]["document"] == ("试卷正文" if target == "paper" else "答题卡")
    db_session.refresh(question)
    assert question.content == original


def test_bundle_reports_the_first_failed_document_and_stops(client, db_session, monkeypatch):
    from main import LOCAL_TOKEN

    question = Question(content="题干正常。", answer_markdown="解析正常。", question_type="detailed_answer")
    db_session.add(question)
    db_session.commit()
    calls = []
    def compile_pdf(source, images):
        calls.append(source)
        return (b"complete main pdf", "ok") if len(calls) == 1 else (None, "bad answer formula")
    monkeypatch.setattr(paper_export_api, "compile_tex_to_pdf", compile_pdf)
    monkeypatch.setattr(paper_export_api, "explain_latex_compile_error", lambda *_: {
        "summary": "解析公式有误", "question_id": str(question.id), "field": "answer_markdown", "fixes": []})
    reply = client.post("/api/paper/export/bundle", json={"title": "归档", "paper_type": "exam_19",
        "questions": [{"id": question.id}]}, headers={"X-Local-Token": LOCAL_TOKEN})
    assert reply.status_code == 400, reply.text
    assert reply.json()["diagnostic"]["document"] == "参考答案与解析"
    assert len(calls) == 2


def test_preview_exposes_rendered_pages_and_the_same_pdf(client, db_session, monkeypatch):
    import pymupdf
    from main import LOCAL_TOKEN

    question = Question(content="预览试题", question_type="detailed_answer")
    db_session.add(question)
    db_session.commit()
    with pymupdf.open() as document:
        document.new_page(width=200, height=300)
        pdf = document.tobytes()
    monkeypatch.setattr(paper_export_api, "compile_tex_to_pdf", lambda *_: (pdf, "ok"))

    preview = client.post("/api/paper/preview", json={"questions": [{"id": question.id}]},
                          headers={"X-Local-Token": LOCAL_TOKEN})
    assert preview.status_code == 200, preview.text
    assert preview.json()["pages"] == [[200, 300]]
    url = f"/api/paper/preview/{preview.json()['id']}"
    assert client.get(f"{url}/pdf").content == pdf
    page = client.get(f"{url}/pages/1")
    assert page.headers["content-type"] == "image/png" and page.content.startswith(b"\x89PNG")
    assert client.get(f"{url}/pages/2").status_code == 404

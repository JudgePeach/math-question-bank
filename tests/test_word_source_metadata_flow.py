"""Word imports keep source bodies local and bound paid fallback attempts."""
from copy import deepcopy
import hashlib
import json
import uuid

import pytest

import main
from mathbank import document_docx_worker, docx_helper
from mathbank.task_manager import TaskCancelled


SOURCE = "1. 已知 $x=1$，求 $x+1$ 的值。"


class Response:
    status_code = 200

    def __init__(self, parsed):
        self.parsed = parsed

    def json(self):
        return {"choices": [{"finish_reason": "stop", "message": {
            "content": json.dumps(self.parsed, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}


def setup_word(monkeypatch, tmp_path):
    native = docx_helper._new_diagnostics()
    monkeypatch.setattr(document_docx_worker, "extract_docx_markdown", lambda *_args, **_kwargs: {
        "success": True, "markdown": SOURCE, "image_paths": [], "image_count": 0,
        "diagnostics": deepcopy(native),
    })
    monkeypatch.setattr(main, "TMP_UPLOAD_DIR", tmp_path)
    monkeypatch.setenv("PREFER_PARSE_MODEL", "DEEPSEEK/deepseek-flash")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key-no-real-network")
    monkeypatch.setattr("requests.sessions.Session.request", lambda *_a, **_k: pytest.fail("Network forbidden"))
    curriculum = main.get_current_curriculum()
    category, chapters = next(iter(curriculum.items()))
    chapter = next(iter(chapters))
    fields = {"question_type": "detailed_answer", "category_compulsory": category,
              "category_chapter": chapter, "category_knowledge": "", "difficulty": "challenge"}
    return fields


def run_task(on_created=lambda _task_id: None, *, resume_state=None):
    task_id = "metadata-flow-" + uuid.uuid4().hex
    main.DOCUMENT_TASKS.create(task_id, document_type="docx", temp_assets=[])
    on_created(task_id)
    try:
        main.run_docx_parsing_task(task_id, b"isolated-test", "试题.docx",
                                   docx_verify_suspicions=False, resume_state=resume_state)
        return main.DOCUMENT_TASKS.snapshot(task_id)
    finally:
        main.DOCUMENT_TASKS.remove(task_id)


@pytest.mark.parametrize("changed_field", [None, "source_sha256", "source_markdown"])
def test_resumed_word_split_checks_source_and_makes_no_new_model_request(monkeypatch, tmp_path, changed_field):
    fields = setup_word(monkeypatch, tmp_path)
    checkpoint = {
        "source_sha256": hashlib.sha256(b"isolated-test").hexdigest(),
        "source_markdown": SOURCE,
        "split_questions": [{"content": SOURCE.removeprefix("1. "), "answer_markdown": "", "referenced_images": [], **fields}],
        "preserved_indices": [],
    }
    if changed_field:
        checkpoint[changed_field] = "changed"
    saved = deepcopy(checkpoint)

    def unexpected_request(*args, **kwargs):
        pytest.fail("Restoring an accepted split must not make a new model request")

    monkeypatch.setattr(document_docx_worker, "post_chat_completion", unexpected_request)
    monkeypatch.setattr(main, "parse_paper_text_internal", unexpected_request)
    task = run_task(resume_state=checkpoint)
    assert checkpoint == saved
    if changed_field:
        assert task["status"] == "error" and "不能复用旧拆题结果" in task["error"]
    else:
        assert task["status"] == "completed", task.get("error")
        assert task["data"][0]["content"] == checkpoint["split_questions"][0]["content"]
        assert task["docx_resume_state"] == checkpoint


def test_verified_source_has_one_metadata_post_and_no_source_echo(monkeypatch, tmp_path):
    fields = setup_word(monkeypatch, tmp_path)
    calls = []

    def post(_provider, payload, **kwargs):
        calls.append((deepcopy(payload), kwargs))
        assert kwargs["retry_connection"] is False and kwargs["allow_redirects"] is False
        items = json.loads(payload["messages"][1]["content"])["items"]
        return Response({"items": [{"id": item["id"], **fields} for item in items]})

    monkeypatch.setattr(document_docx_worker, "post_chat_completion", post)
    task = run_task()
    assert task["status"] == "completed"
    assert len(calls) == 1
    assert task["diagnostics"]["word_source_metadata"]["status"] == "used"
    assert len(task["data"]) == 1
    assert "$x=1$" in task["data"][0]["content"]
    assert "$x+1$" in task["data"][0]["content"]
    assert task["data"][0]["answer_markdown"] == ""


def test_unknown_metadata_id_stops_without_guessing_or_full_source_rewrite(monkeypatch, tmp_path):
    fields = setup_word(monkeypatch, tmp_path)
    calls = []

    def post(_provider, payload, **kwargs):
        calls.append((deepcopy(payload), kwargs))
        assert kwargs["retry_connection"] is False and kwargs["allow_redirects"] is False
        if len(calls) == 1:
            return Response({"items": [{"id": "not-a-source-id", **fields}]})
        return Response({"questions": [{"content": "已知 $x=1$，求 $x+1$ 的值。",
                                        "answer_markdown": "", "referenced_images": [], "source": "", **fields}]})

    monkeypatch.setattr(document_docx_worker, "post_chat_completion", post)
    task = run_task()
    assert task["status"] == "error"
    assert len(calls) == 1
    assert task["diagnostics"]["word_source_metadata"]["status"] == "metadata_rejected"
    assert task["diagnostics"]["word_source_metadata"]["no_fallback"] is True


@pytest.mark.parametrize("mistake", ["type", "difficulty", "extra", "explicit_type"])
def test_optional_metadata_error_keeps_word_source_and_only_one_post(monkeypatch, tmp_path, mistake):
    fields = setup_word(monkeypatch, tmp_path)
    if mistake == "explicit_type":
        native = docx_helper._new_diagnostics()
        monkeypatch.setattr(document_docx_worker, "extract_docx_markdown", lambda *_a, **_k: {
            "success": True, "markdown": "三、解答题\n" + SOURCE, "image_paths": [],
            "image_count": 0, "diagnostics": deepcopy(native)})
    calls = []
    def post(_provider, payload, **kwargs):
        calls.append(deepcopy(payload))
        items = json.loads(payload["messages"][1]["content"])["items"]
        rows = [{"id": item["id"], **fields} for item in items]
        if mistake == "type": rows[0]["question_type"] = ["bad-type"]
        elif mistake == "difficulty": rows[0]["difficulty"] = "not-supported"
        elif mistake == "explicit_type": rows[0]["question_type"] = "single_choice"
        else: rows[0]["reason"] = "untrusted optional diagnostic"
        return Response({"items": rows})
    monkeypatch.setattr(document_docx_worker, "post_chat_completion", post)
    task = run_task()
    assert task["status"] == "completed", task
    assert len(calls) == 1 and task["diagnostics"]["word_source_metadata"]["status"] == "used"
    question = task["data"][0]
    assert "$x=1$" in question["content"] and "$x+1$" in question["content"]
    assert question["answer_markdown"] == "" and question["classification_review"]
    if mistake == "type": assert question["question_type"] == ""
    elif mistake == "difficulty": assert question["difficulty"] is None
    elif mistake == "explicit_type":
        assert question["question_type"] == "detailed_answer"
        assert question["classification_review"]["required"] is False


def test_plan_preparation_failure_preserves_the_original_split_path(monkeypatch, tmp_path):
    fields = setup_word(monkeypatch, tmp_path)

    def broken_plan(*_args, **_kwargs):
        raise ValueError("local preparation failure")

    monkeypatch.setattr(document_docx_worker, "prepare_word_source_metadata", broken_plan)
    captured = []
    monkeypatch.setattr(main, "parse_paper_text_internal", lambda *_a, **_k: captured.append(True) or [
        {"content": "已知 $x=1$，求 $x+1$ 的值。", "answer_markdown": "",
         "referenced_images": [], "source": "", **fields}])
    task = run_task()
    assert task["status"] == "completed" and len(captured) == 1
    assert task["diagnostics"]["word_source_metadata"]["calls"] == 0


def test_cancelled_metadata_request_never_starts_full_source_fallback(monkeypatch, tmp_path):
    setup_word(monkeypatch, tmp_path)
    active = []

    def cancel(*_args, **_kwargs):
        main.DOCUMENT_TASKS.cancel(active[0])
        raise TaskCancelled("isolated cancellation")

    monkeypatch.setattr(document_docx_worker, "request_word_source_metadata", cancel)
    monkeypatch.setattr(main, "parse_paper_text_internal", lambda *_a, **_k: pytest.fail("Cancelled task retried"))
    task = run_task(active.append)
    assert task["status"] == "cancelled"


def test_network_failure_after_cancellation_does_not_send_another_post(monkeypatch, tmp_path):
    import requests
    setup_word(monkeypatch, tmp_path)
    active, calls = [], []

    def failed_post(*_args, **_kwargs):
        calls.append(True)
        main.DOCUMENT_TASKS.cancel(active[0])
        raise requests.ConnectionError("request failed after the cancellation")

    monkeypatch.setattr(document_docx_worker, "post_chat_completion", failed_post)
    task = run_task(active.append)
    assert task["status"] == "cancelled"
    assert len(calls) == 1
    assert task["diagnostics"]["word_source_metadata"]["status"] == "cancelled"


def test_source_body_postprocessing_keeps_literal_escape_bytes(monkeypatch, tmp_path):
    setup_word(monkeypatch, tmp_path)
    content = r"阅读代码 `print(\n)`，比较 $\underline{AB}$。"
    answer = r"保留原代码 `value=\n`。"
    result = main.post_process_pdf_parsed_questions([
        {"content": content, "answer_markdown": answer, "referenced_images": []}],
        "源件", source_body_preserved=True)
    assert result[0]["content"] == content
    assert result[0]["answer_markdown"] == answer


@pytest.mark.parametrize("literal", ["`[EXTRACTED_ORIGINAL]`", r"\texttt{[EXTRACTED_ORIGINAL]}"])
def test_final_answer_prefix_does_not_erase_literal_original_markers(literal):
    from mathbank.paper_parse import finalize_source_answers
    original = "原始代码 " + literal + "。"
    questions = [{"content": "解释代码。", "answer_markdown": "[EXTRACTED_ORIGINAL]" + original}]
    finalize_source_answers(questions, original)
    assert questions[0]["answer_markdown"] == original
    assert not questions[0].get("source_review", {}).get("required")


def test_literal_origin_marker_does_not_certify_an_unmarked_model_answer():
    from mathbank.paper_parse import finalize_source_answers
    original = "阅读 `[EXTRACTED_ORIGINAL]` 标记。"
    questions = [{"content": "解释标记。", "answer_markdown": original}]
    finalize_source_answers(questions, original)
    assert questions[0]["answer_markdown"] == original
    assert questions[0]["source_review"]["required"] is True


def test_literal_source_image_path_is_not_promoted_to_a_question_asset(monkeypatch, tmp_path):
    setup_word(monkeypatch, tmp_path)
    literal = "示例 `![](/static/uploads/tmp/ghost.png)`。"
    actual = "![](/static/uploads/tmp/real.png)"
    questions = [{"content": literal + "\n\n" + actual, "answer_markdown": "",
                  "referenced_images": ["/static/uploads/tmp/real.png"]}]
    result = main.post_process_pdf_parsed_questions(questions, "源件", source_body_preserved=True)
    assert result[0]["content"] == literal + "\n\n" + actual
    assert result[0]["image_paths"] == ["/static/uploads/tmp/real.png"]

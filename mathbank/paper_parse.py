"""Validation and source-answer handling for paper splitting responses."""

import copy
import os
from copy import deepcopy
from typing import Any, Callable

from mathbank.ai_http import post_chat_completion
from mathbank.ai_json import parse_ai_json
from mathbank.ai_knowledge_points import bind_ai_knowledge_catalog, load_ai_knowledge_catalog
from mathbank.ai_providers import apply_model_thinking_policy, resolve_text_provider, supports_pdf_split_stream
from mathbank.import_classification import normalize_import_classifications
from mathbank.import_formula_review import restore_math_escapes
from mathbank.math_markdown import normalize_question_math_markdown
from mathbank.prompts import build_pdf_parse_system_prompt
from mathbank.ai_stream import reserve_stream_attempts, receive_completion
from mathbank.document_requests import DOCUMENT_AI_TIMEOUT_SECONDS
from mathbank.pdf_vision_request import PDFVisionResponseError, collected_usage, request_pdf_vision


PAPER_SPLIT_TIMEOUT_SECONDS = DOCUMENT_AI_TIMEOUT_SECONDS
PAPER_SPLIT_CACHE_MAX_CHARACTERS = 500_000


def request_pdf_paper_completion(
    provider, payload: dict, *, post: Callable, raw_markdown: str = "",
    diagnostics: dict | None = None,
    completion_parser: Callable | None = None,
    diagnostics_key: str = "pdf_splitting",
    label: str = "PDF 试卷拆题",
    max_attempts: int = 2,
    on_completion: Callable[[dict], None] | None = None,
    check_cancelled: Callable[[], None] = lambda: None,
    report_attempt: Callable[[dict], None] = lambda _event: None,
) -> Any:
    """Retry only the PDF's prepared text request; never repeat page extraction."""
    report = diagnostics if diagnostics is not None else {}
    if type(max_attempts) is not int or max_attempts not in (1, 2):
        raise ValueError("PDF 拆题请求最多允许1或2次尝试。")
    if not provider.api_key or not provider.chat_completions_url:
        raise ValueError("PDF 试卷拆题所用的模型服务未配置。")
    split_report = {"timeout_seconds": PAPER_SPLIT_TIMEOUT_SECONDS, "max_attempts": max_attempts,
                    "calls": 0, "retries": 0, "attempts": [], "usage": {}, "usage_complete": False}
    report[diagnostics_key] = split_report
    attempt_metadata = {}
    use_stream = supports_pdf_split_stream(provider) if hasattr(provider, "provider_code") else False
    if use_stream:
        payload = {**payload, "stream": True}
    stream_observation = {"http_started": False}

    def record(event):
        nonlocal attempt_metadata, stream_observation
        if event["status"] == "running":
            attempt_metadata = {}
            stream_observation = {"http_started": False}
        if use_stream:
            event["http_started"] = stream_observation["http_started"]
        if "output_characters" in attempt_metadata:
            event["output_characters"] = attempt_metadata["output_characters"]
        previous = next((item for item in split_report["attempts"] if item["attempt"] == event["attempt"]), None)
        if previous is None:
            split_report["attempts"].append(deepcopy(event))
        else:
            previous.update(deepcopy(event))
        if use_stream:
            current = split_report["attempts"][-1]
            if current.get("stream_usage") and not event.get("usage"):
                current["usage"] = dict(current["stream_usage"])
        split_report["attempts_started"] = len(split_report["attempts"])
        split_report["calls"] = (sum(item.get("http_started", False) for item in split_report["attempts"])
                                 if use_stream else len(split_report["attempts"]))
        split_report["retries"] = sum(item["attempt"] > 1 and (not use_stream or item.get("http_started", False))
                                      for item in split_report["attempts"])
        split_report["usage"] = collected_usage(split_report["attempts"])
        split_report["usage_complete"] = all(all(key in item["usage"] for key in
                                                ("prompt_tokens", "completion_tokens", "total_tokens"))
                                            and item.get("stream_complete", True)
                                            for item in split_report["attempts"])
        report_attempt(event)

    def validate(body):
        nonlocal attempt_metadata
        attempt_metadata = {}
        choices = body.get("choices") if isinstance(body, dict) else None
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            message = choices[0].get("message")
            raw = message.get("content") if isinstance(message, dict) else None
            attempt_metadata["output_characters"] = len(raw) if isinstance(raw, str) else 0
        if (isinstance(choices, list) and choices and isinstance(choices[0], dict)
                and choices[0].get("finish_reason") == "content_filter"):
            raise PDFVisionResponseError("PDF 试卷拆题被服务方过滤，未接受结果。", retryable=False)
        if use_stream and (not isinstance(body, dict) or not body.get("_stream_complete", False)
                           or body.get("_stream_error")):
            raise PDFVisionResponseError("PDF 试卷流式响应未完整stop并收到DONE，未采用不完整结果。")
        if (isinstance(choices, list) and choices and isinstance(choices[0], dict)
                and choices[0].get("finish_reason") not in (None, "stop")):
            raise PDFVisionResponseError(f"{label}未正常完成，未采用不完整结果。")
        if on_completion is not None:
            on_completion(body)
            check_cancelled()
        questions = (completion_parser(body, attempt_metadata) if completion_parser is not None
                     else parse_paper_completion(body, raw_markdown=raw_markdown, diagnostics=attempt_metadata,
                                                 allow_partial_questions=True))
        return {"questions": questions, "parse_diagnostics": attempt_metadata}

    def run(request_post):
        return request_pdf_vision(
            provider, payload, post=request_post, validate=validate,
            label=label, stage="paper_split", timeout_seconds=PAPER_SPLIT_TIMEOUT_SECONDS,
            max_attempts=max_attempts,
            check_cancelled=check_cancelled, report_attempt=record,
        )

    if use_stream:
        # Reserving precedes the shared helper's attempt/POST accounting. Each
        # daemon keeps its own permit until public close eventually completes.
        with reserve_stream_attempts(max_attempts, check_cancelled=check_cancelled,
                                     timeout_seconds=PAPER_SPLIT_TIMEOUT_SECONDS) as permits:
            pending = iter(permits)
            def stream_progress(stats):
                current = split_report["attempts"][-1] if split_report["attempts"] else None
                if current is not None:
                    current.update(stats)
                    if "stream_usage" in stats:
                        current["usage"] = dict(stats["stream_usage"])
                    current["http_started"] = stream_observation["http_started"]
                    split_report["calls"] = sum(item.get("http_started", False) for item in split_report["attempts"])
                    split_report["retries"] = sum(item["attempt"] > 1 and item.get("http_started", False)
                                                  for item in split_report["attempts"])
                    report_attempt({**current, "stream_progress": True})
            def stream_post(config, data, **kwargs):
                return receive_completion(config, data, post=post, permit=next(pending),
                                          timeout_seconds=kwargs["timeout"], check_cancelled=check_cancelled,
                                          progress=stream_progress, observation=stream_observation)
            result = run(stream_post)
    else:
        result = run(post)
    report.update(result["parse_diagnostics"])
    # The aggregate belongs to the split request, independent of page vision.
    report["usage"] = split_report["usage"]
    return result["questions"]


def parse_paper_completion(
    response: dict[str, Any],
    *,
    raw_markdown: str = "",
    diagnostics: dict[str, Any] | None = None,
    allow_partial_questions: bool = False,
) -> list[dict[str, Any]]:
    """Validate completion boundaries before accepting any question candidates.

    Keep only bounded, content-free response metadata in task diagnostics.
    A syntactically valid but truncated JSON object is still incomplete.
    PDF callers may retain individually usable cards from a complete reply;
    rejected entries remain explicit diagnostics, never inferred question text.
    """
    report = diagnostics if diagnostics is not None else {}
    choices = response.get("choices") if isinstance(response, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ValueError("AI 未返回有效的拆题结果。")
    choice = choices[0]
    finish_reason = choice.get("finish_reason")
    report["finish_reason"] = str(finish_reason or "unknown")[:64]
    message = choice.get("message")
    raw = message.get("content") if isinstance(message, dict) else None
    report["output_characters"] = len(raw) if isinstance(raw, str) else 0
    usage = response.get("usage")
    if isinstance(usage, dict):
        report["usage"] = {
            key: usage[key]
            for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            if isinstance(usage.get(key), int) and not isinstance(usage[key], bool)
        }
    if finish_reason in ("length", "max_tokens", "max_output_tokens"):
        raise ValueError("AI 拆题输出被截断，结果可能漏题。请分段导入或调整模型后重试。")
    if finish_reason in ("content_filter", "tool_calls", "function_call"):
        raise ValueError("AI 未正常完成拆题，未接收不完整的题目结果。")
    if finish_reason not in (None, "stop"):
        raise ValueError("AI 未正常完成拆题，未接收不完整的题目结果。")
    parsed = parse_ai_json(raw, raw_markdown=raw_markdown)
    if isinstance(parsed, dict):
        if "questions" in parsed:
            questions = parsed["questions"]
        elif "data" in parsed:
            questions = parsed["data"]
        else:
            questions = next((value for value in parsed.values() if isinstance(value, list)), [parsed])
    else:
        questions = parsed
    if not isinstance(questions, list) or not questions:
        raise ValueError("AI 未返回有效的题目对象列表。")
    if not allow_partial_questions and not all(isinstance(q, dict) for q in questions):
        raise ValueError("AI 未返回有效的题目对象列表。")
    accepted, rejected = [], []
    for index, question in enumerate(questions, start=1):
        reason, message = None, None
        if not isinstance(question, dict):
            reason, message = "invalid_question", "AI 未返回有效的题目对象列表。"
        elif not isinstance(question.get("content"), str) or not question["content"].strip():
            reason = "missing_content"
            message = f"AI 返回的第 {index} 题缺少有效题干，已停止导入以避免静默漏题。"
        elif question.get("answer_markdown") is not None and not isinstance(question.get("answer_markdown", ""), str):
            reason, message = "invalid_answer", f"AI 返回的第 {index} 题答案格式无效。"
        if reason:
            if not allow_partial_questions:
                raise ValueError(message)
            rejected.append({"index": index, "reason": reason})
            continue
        if question.get("answer_markdown") is None:
            question["answer_markdown"] = ""
        for field in ("content", "answer_markdown"):
            question[field] = restore_math_escapes(question[field])
        if not isinstance(question.get("referenced_images"), list):
            question["referenced_images"] = []
        else:
            # Optional model metadata must not discard otherwise valid text or
            # inline images during later asset bookkeeping. Do not guess paths
            # from objects/numbers; source reconciliation still checks markup.
            question["referenced_images"] = list(dict.fromkeys(
                item.strip() for item in question["referenced_images"]
                if isinstance(item, str) and item.strip()
            ))
        if not isinstance(question.get("source"), str):
            question["source"] = ""
        # The model cannot assert that a source check or teacher review passed.
        question.pop("source_review", None)
        accepted.append(question)
    if allow_partial_questions:
        report["pdf_question_validation"] = {
            "received_count": len(questions), "accepted_count": len(accepted),
            "rejected_count": len(rejected), "partial": bool(rejected), "rejected_items": rejected,
        }
    if not accepted:
        raise ValueError("AI 返回的题目均缺少有效题干或答案格式无效，未接收无效题目。")
    return accepted


def finalize_source_answers(questions: list[dict[str, Any]], source: str) -> None:
    """Retain uncertain answer candidates for review, after source reconciliation.

    A missing origin marker must not erase source formulas before they can be
    compared. It also must not promote a generated answer to an original one.
    """
    marker = "[EXTRACTED_ORIGINAL]"
    for question in questions:
        answer = question.get("answer_markdown") or ""
        stripped = answer.strip()
        marked_original = stripped.startswith(marker)
        # The protocol owns only its leading prefix. A marker quoted inside
        # source code, a text macro or prose is still original source data.
        question["answer_markdown"] = (stripped[len(marker):].strip()
                                       if marked_original else stripped)
        if not stripped or marked_original:
            continue
        review = question.setdefault("source_review", {})
        review["required"] = True
        reason = "答案未注明原卷来源，可能是模型补写，请对照原文确认。"
        reasons = review.setdefault("reasons", [])
        if reason not in reasons:
            reasons.append(reason)
        if not review.get("source_excerpt") or question["answer_markdown"] not in review["source_excerpt"]:
            # The question's source fragment may exclude an answer section at
            # the end of the paper. Keep that evidence available for review.
            review["source_excerpt"] = source


def validate_import_knowledge(questions: list[dict], curriculum: dict, *, diagnostics=None) -> None:
    """Preserve imported source bodies while flagging uncertain placement."""
    normalize_import_classifications(questions, curriculum, diagnostics)


def parse_paper_text_internal(
    latex_content: str,
    generate_answers_bool: bool,
    *,
    get_current_curriculum: Callable[[], dict],
    diagnostics: dict | None = None,
    preserve_source_answers: bool = False,
    pdf_retry: bool = False,
    pdf_max_attempts: int = 2,
    check_cancelled=lambda: None,
    report_attempt=lambda _event: None,
    connection_retry: bool = True,
    model_config: str = "",
) -> list:
    """内部通用函数：调用选定的 LLM 接口，将 LaTeX 试卷内容解析拆分为结构化 JSON 卡片"""
    check_cancelled()
    parse_model = model_config or os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")
    provider = resolve_text_provider(parse_model)
    api_key = provider.api_key
    api_base = provider.api_base
    model_name = provider.model_name
    provider_name = provider.provider_label

    if not api_key:
        raise ValueError(f"未配置对应的 API Key ({provider.credential_label})，无法智能拆解试卷！请在工作台右上角设置面板进行配置。")

    curriculum = copy.deepcopy(get_current_curriculum())
    knowledge_catalog = copy.deepcopy(load_ai_knowledge_catalog())
    system_instructions = build_pdf_parse_system_prompt(
        curriculum, generate_answers_bool, knowledge_catalog
    )

    max_output_tokens = 65536

    data = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system_instructions},
            {"role": "user", "content": latex_content}
        ],
        "response_format": {
            "type": "json_object"
        },
        "temperature": 0.2,
        "max_tokens": max_output_tokens
    }

    data = apply_model_thinking_policy(
        data,
        provider=provider,
        task="parse",
    )

    if pdf_retry:
        parsed_questions = request_pdf_paper_completion(
            provider, data, post=post_chat_completion,
            raw_markdown="" if preserve_source_answers else latex_content,
            diagnostics=diagnostics, max_attempts=pdf_max_attempts,
            check_cancelled=check_cancelled, report_attempt=report_attempt,
        )
    else:
        check_cancelled()
        transport_kwargs = ({"retry_connection": False, "allow_redirects": False}
                            if not connection_retry else {})
        response = post_chat_completion(
            provider,
            data,
            timeout=PAPER_SPLIT_TIMEOUT_SECONDS,
            provider_name=provider_name,
            **transport_kwargs,
        )
        check_cancelled()
        parsed_questions = parse_paper_completion(
            response.json(),
            raw_markdown="" if preserve_source_answers else latex_content,
            diagnostics=diagnostics,
        )
    for question in parsed_questions:
        bind_ai_knowledge_catalog(question, knowledge_catalog)
    if preserve_source_answers:
        validate_import_knowledge(parsed_questions, curriculum, diagnostics=diagnostics)
        # Compare the original response before answer filtering or formula edits.
        return parsed_questions

    validate_import_knowledge(parsed_questions, curriculum, diagnostics=diagnostics)

    # 强制进行静默净化：若未勾选自动生成答案，则对于没有带有 [EXTRACTED_ORIGINAL] 的解析和解答，将其强行抹平为空。
    for q in parsed_questions:
        ans = q.get("answer_markdown", "")
        if not ans:
            q["answer_markdown"] = ""
        elif not generate_answers_bool:
            if "[EXTRACTED_ORIGINAL]" in ans:
                q["answer_markdown"] = ans.replace("[EXTRACTED_ORIGINAL]", "").strip()
            else:
                q["answer_markdown"] = ""
        else:
            q["answer_markdown"] = ans.replace("[EXTRACTED_ORIGINAL]", "").strip()

        for field in ("content", "answer_markdown"):
            value = q.get(field, "")
            if isinstance(value, str) and value:
                q[field] = normalize_question_math_markdown(value)

    return parsed_questions

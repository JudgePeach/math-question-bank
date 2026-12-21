"""AI answers and single-question classification for the workbench."""

import copy
import json
import os
import time
from typing import Callable, Optional

import requests
from fastapi import APIRouter, Depends, Form
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session

from mathbank.ai_classification import (
    CLASSIFICATION_TIMEOUT_SECONDS, build_classification_user_message, parse_classification_response,
)
from mathbank.ai_http import post_chat_completion
from mathbank.ai_knowledge_points import annotate_ai_knowledge_points, load_ai_knowledge_catalog
from mathbank.ai_providers import apply_model_thinking_policy, resolve_text_provider
from mathbank.ai_timeouts import AI_REQUEST_TIMEOUT_SECONDS
from mathbank.classification_policy import public_classification_policy, resolve_classification_policy
from mathbank.database import get_db
from mathbank.import_classification import normalize_import_classifications
from mathbank.prompts import build_ai_solve_prompts, build_classification_system_prompt
from mathbank.question_types import detect_structured_question_form, normalize_ai_question_form


solve_router = APIRouter()


def _solution_events(provider, provider_name, data):
    data["stream"] = True
    try:
        response = post_chat_completion(
            provider,
            data,
            timeout=AI_REQUEST_TIMEOUT_SECONDS,
            stream=True,
            check_status=False,
        )
        if response.status_code != 200:
            error_msg = f"{provider_name} 接口错误: HTTP {response.status_code}"
            yield f"data: {json.dumps({'status': 'error', 'message': error_msg}, ensure_ascii=False)}\n\n"
            return

        reasoning_count = 0
        content_count = 0

        for line in response.iter_lines():
            if not line:
                continue
            line_str = line.decode("utf-8").strip()
            if line_str.startswith("data:"):
                data_content = line_str[5:].strip()
                if data_content == "[DONE]":
                    break
                try:
                    chunk_json = json.loads(data_content)

                    # 优先读取接口可能返回的官方 usage 统计
                    usage = chunk_json.get("usage")
                    if usage and isinstance(usage, dict):
                        c_tok = usage.get("completion_tokens")
                        r_tok = usage.get("completion_tokens_details", {}).get("reasoning_tokens") if isinstance(usage.get("completion_tokens_details"), dict) else None
                        if c_tok is not None:
                            content_count = max(content_count, c_tok)
                        if r_tok is not None:
                            reasoning_count = max(reasoning_count, r_tok)

                    delta = chunk_json.get("choices", [{}])[0].get("delta", {})
                    reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
                    content_piece = delta.get("content") or ""

                    # 针对不同模型的流式数据块进行动态 Token 数量估算（兼容大 Chunk 输出模型如 Gemini Flash）
                    if reasoning:
                        cjk_c = sum(1 for c in reasoning if '\u4e00' <= c <= '\u9fff' or '\u3000' <= c <= '\u303f' or '\uff00' <= c <= '\uffef')
                        oth_c = len(reasoning) - cjk_c
                        reasoning_count += max(1, int(cjk_c * 1.2 + oth_c / 4.0 + 0.99))
                    if content_piece:
                        cjk_c = sum(1 for c in content_piece if '\u4e00' <= c <= '\u9fff' or '\u3000' <= c <= '\u303f' or '\uff00' <= c <= '\uffef')
                        oth_c = len(content_piece) - cjk_c
                        content_count += max(1, int(cjk_c * 1.2 + oth_c / 4.0 + 0.99))

                    if reasoning or content_piece:
                        yield f"data: {json.dumps({'status': 'processing', 'reasoning': reasoning, 'content': content_piece, 'reasoning_count': reasoning_count, 'content_count': content_count}, ensure_ascii=False)}\n\n"
                except Exception:
                    continue
        yield f"data: {json.dumps({'status': 'done'}, ensure_ascii=False)}\n\n"
    except requests.exceptions.Timeout:
        friendly_msg = (
            f"AI 解析生成超时（限制为 {AI_REQUEST_TIMEOUT_SECONDS} 秒）。这通常是因为 {provider_name} "
            f"服务端当前排队拥堵或推理速度过慢。建议您稍后再试，或在设置中切换为「DeepSeek 官方」或「阿里百炼」等更稳定的接口平台。"
        )
        yield f"data: {json.dumps({'status': 'error', 'message': friendly_msg}, ensure_ascii=False)}\n\n"
    except Exception as e:
        yield f"data: {json.dumps({'status': 'error', 'message': f'AI 解析生成出错: {str(e)}'}, ensure_ascii=False)}\n\n"


@solve_router.post("/api/ai/solve")
def ai_solve(
    content: str = Form(...),
    question_type: str = Form("detailed_answer"),
    ocr_result: str = Form(""),
    custom_prompt: str = Form(""),
    thinking: str = Form("enabled"),
    model: str = Form(""),
    stream: str = Form("false")
):
    provider = resolve_text_provider(model or os.getenv("PREFER_SOLVE_MODEL") or "deepseek-v4-pro")
    api_key = provider.api_key
    model_name = provider.model_name
    provider_name = provider.credential_label

    if not api_key:
        return JSONResponse(
            content={
                "status": "error",
                "message": f"未配置对应的 API Key ({provider_name})，无法智能解答！请在工作台右上角设置面板进行配置。"
            },
            status_code=400
        )

    try:
        system_instructions, user_prompt = build_ai_solve_prompts(
            question_type=question_type,
            content=content,
            ocr_result=ocr_result,
            custom_prompt=custom_prompt,
        )

        # Keep the legacy fallback cap for older Bailian models. Current
        # Qwen3.7/3.8 requests are converted below to max_completion_tokens.
        max_output_tokens = 8192 if provider.provider_code == "bailian" else 16384

        data = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": system_instructions},
                {"role": "user", "content": user_prompt}
            ],
            "max_tokens": max_output_tokens
        }

        data["temperature"] = 0.2
        data = apply_model_thinking_policy(
            data,
            provider=provider,
            task="solve",
            thinking_enabled=thinking == "enabled",
        )

        if stream == "true":

            return StreamingResponse(_solution_events(provider, provider_name, data), media_type="text/event-stream")

        # The same bounded wait applies to streamed and ordinary reasoning.
        response = post_chat_completion(
            provider,
            data,
            timeout=AI_REQUEST_TIMEOUT_SECONDS,
            provider_name=provider_name,
        )

        res_json = response.json()

        msg_obj = res_json.get("choices", [{}])[0].get("message", {})
        ai_message = msg_obj.get("content") or ""
        reasoning_content = msg_obj.get("reasoning_content") or ""

        # Robust fallback: if content is empty but reasoning is present, use reasoning as explanation
        if not ai_message and reasoning_content:
            ai_message = f"【深度思考推理过程】\n{reasoning_content}\n\n【参考解析】已成功生成推理步骤。如果需要标准的三板块排版，请尝试在控制面板中关闭「AI 深度思考推理」再次生成。"

        if not ai_message:
            print(
                f"[Solve API] Provider returned an empty message "
                f"(provider={provider.provider_code}, status={response.status_code})."
            )
            raise Exception(f"{provider_name} 返回了空消息，请检查 API 或账户余额。")

        return {
            "status": "success",
            "solution": ai_message
        }
    except requests.exceptions.Timeout:
        friendly_msg = (
            f"AI 解析生成超时（限制为 {AI_REQUEST_TIMEOUT_SECONDS} 秒）。这通常是因为 {provider_name} "
            f"服务端当前排队拥堵或推理速度过慢。建议您稍后再试，或在设置中切换为「DeepSeek 官方」或「阿里百炼」等更稳定的接口平台。"
        )
        return JSONResponse(
            content={"status": "error", "message": friendly_msg},
            status_code=500
        )
    except Exception as e:
        return JSONResponse(
            content={"status": "error", "message": f"AI 解析生成出错: {str(e)}"},
            status_code=500
        )


def create_classification_router(
    *, get_current_curriculum: Callable[[], dict], get_active_version_code: Callable[[], str],
    uploads_dir, upload_url_prefix: str,
) -> APIRouter:
    router = APIRouter()

    @router.post("/api/ai/classify")
    def ai_classify(content: str = Form(...), answer_markdown: str = Form(""),
                    review_markdown: str = Form(""), db: Session = Depends(get_db),
                    expected_version_code: Optional[str] = Form(None), quality: Optional[str] = Form(None)):
        try:
            classify_policy = resolve_classification_policy(mode=quality if isinstance(quality, str) else None)
        except ValueError as exc:
            return JSONResponse(content={"status": "error", "message": str(exc)}, status_code=400)
        classify_model = (
            os.getenv("PREFER_CLASSIFY_MODEL")
            or os.getenv("DEEPSEEK_CLASSIFY_MODEL")
            or os.getenv("PREFER_PARSE_MODEL")
            or "deepseek-flash"
        )

        provider = resolve_text_provider(classify_model)
        api_key = provider.api_key
        model_name = provider.model_name
        provider_name = provider.credential_label

        if not api_key:
            return JSONResponse(
                content={
                    "status": "error",
                    "message": f"未配置对应的 API Key ({provider_name})，无法自动智能分类！请在工作台右上角设置面板进行配置。"
                },
                status_code=400
            )

        try:
            version_code = get_active_version_code()
            if isinstance(expected_version_code, str) and expected_version_code != version_code:
                return JSONResponse(content={"status": "error", "message": "当前教材版本已变化，请刷新后重新分类。"}, status_code=409)
            curriculum = copy.deepcopy(get_current_curriculum())
            knowledge_catalog = copy.deepcopy(load_ai_knowledge_catalog(db))
            system_instructions = build_classification_system_prompt(curriculum, knowledge_catalog)
            question_input = {"content": content,
                              "answer_markdown": answer_markdown if isinstance(answer_markdown, str) else "",
                              "review_markdown": review_markdown if isinstance(review_markdown, str) else ""}
            user_message, input_context, input_warnings = build_classification_user_message(
                question_input, provider, uploads_dir=uploads_dir, url_prefix=upload_url_prefix)
            if input_context.get("image_manifest"):
                from mathbank.prompts import build_classification_image_evidence_rule
                system_instructions += build_classification_image_evidence_rule()
            started = time.monotonic()
            data = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_instructions},
                    user_message
                ],
                "response_format": {
                    "type": "json_object"
                },
                "temperature": 0.2,
                "max_tokens": classify_policy.output_tokens
            }

            data = apply_model_thinking_policy(
                data,
                provider=provider,
                task="classify",
                thinking_enabled=classify_policy.thinking_enabled,
            )

            response = post_chat_completion(
                provider,
                data,
                timeout=CLASSIFICATION_TIMEOUT_SECONDS,
                provider_name=provider_name,
            )

            result, usage = parse_classification_response(response.json())
            if "knowledge_points" in result:
                question_input["knowledge_points"] = result["knowledge_points"]
            annotate_ai_knowledge_points(question_input, knowledge_catalog,
                                         image_sources=input_context.get("image_manifest"))
            placement = {"category_compulsory": result.get("compulsory", ""),
                         "category_chapter": result.get("chapter", ""),
                         "category_knowledge": result.get("knowledge", "")}
            normalize_import_classifications([placement], curriculum)
            compulsory = placement["category_compulsory"]
            chapter = placement["category_chapter"]
            knowledge = placement["category_knowledge"]
            structured_question_form = detect_structured_question_form(content)
            question_form = structured_question_form or normalize_ai_question_form(
                result.get("question_form")
            )
            question_form_source = "structure" if structured_question_form else "ai"

            # Verification: make sure returned values exist in get_current_curriculum()
            if get_active_version_code() != version_code:
                return JSONResponse(content={"status": "error", "message": "分类期间教材版本已变化，请保留当前编辑并重新分类。"}, status_code=409)
            curr = curriculum
            placement_valid = (compulsory in curr and chapter in curr[compulsory]
                    and isinstance(knowledge, str)
                    and (not knowledge or knowledge in curr[compulsory][chapter]))
            return {
                    "status": "success",
                    "compulsory": compulsory,
                    "chapter": chapter,
                    "knowledge": knowledge,
                    "question_form": question_form,
                    "question_form_source": question_form_source,
                    "knowledge_points": question_input["knowledge_points"],
                    "knowledge_point_warnings": question_input["knowledge_point_warnings"] + input_warnings,
                    "knowledge_point_diagnostics": question_input["knowledge_point_diagnostics"],
                    "placement_valid": placement_valid,
                    "classification_diagnostics": {"elapsed_ms": round((time.monotonic() - started) * 1000),
                        "usage": usage, "input_context": input_context,
                        "policy": public_classification_policy(classify_policy),
                        "effective_output_tokens": data.get("max_completion_tokens", data.get("max_tokens")),
                        "effective_enable_thinking": data.get("enable_thinking"),
                        "effective_reasoning_effort": data.get("reasoning_effort")},
                    "version_code": version_code,
                    **({"classification_review": placement["classification_review"]}
                       if "classification_review" in placement else {}),
                }

        except Exception as e:
            return JSONResponse(
                content={"status": "error", "message": f"AI 智能分类失败: {str(e)}"},
                status_code=500
            )

    return router

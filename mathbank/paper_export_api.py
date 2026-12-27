"""FastAPI routes for paper exports, PDF previews and the Word export runtime."""

import datetime
import os
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from threading import Lock
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from mathbank import paper_pdf_preview
from mathbank.ai_http import post_chat_completion
from mathbank.ai_json import parse_ai_json
from mathbank.ai_providers import apply_model_thinking_policy, resolve_text_provider
from mathbank.ai_timeouts import AI_REQUEST_TIMEOUT_SECONDS
from mathbank.database import FIGURE_SIZE_VALUES, Question, get_db
from mathbank.export_preflight import ExportPreflightError, preflight_paper_export, read_export_preflight
from mathbank.latex_diagnostics import build_local_latex_diagnostic, merge_ai_latex_diagnostic
from mathbank.paper_helper import (
    build_answer_sheet_latex,
    build_latex_document,
    compile_tex_to_pdf,
    create_full_bundle_zip_package,
    create_tex_zip_package,
)
from mathbank.paper_layout import paper_answer_mode, paper_question_overrides
from mathbank.prompts import build_latex_error_explanation_prompts
from mathbank.question_references import export_reference_text, reference_payloads
from mathbank.runtime_components import PANDOC_INSTALL_MANAGER, pandoc_status
from mathbank.word_export_helper import answer_docx_suffix, build_word_document, create_word_bundle_zip


class PaperExportValidationError(ValueError):
    """Raised when a paper export request cannot describe a complete paper."""


def _answer_mode(payload: dict) -> str | None:
    # Old Word clients expect a separate appendix when this key is absent.
    if "answer_mode" not in payload:
        return None
    try:
        return paper_answer_mode(payload["answer_mode"])
    except ValueError as exc:
        raise PaperExportValidationError(str(exc)) from exc


def prepare_paper_export_questions(
    questions_input, db: Session, *, get_active_version_code: Callable[[], str],
) -> list[dict]:
    """Validate an export cart and hydrate every referenced question in order."""
    if not isinstance(questions_input, list) or not questions_input:
        raise PaperExportValidationError("卷面为空，试卷中至少需要包含一道题目。")
    if len(questions_input) > 200:
        raise PaperExportValidationError("单份试卷不能超过 200 道题。")

    normalized_items = []
    seen_question_ids = set()
    for item in questions_input:
        if not isinstance(item, dict):
            raise PaperExportValidationError("试卷题目数据格式不正确。")
        raw_question_id = item.get("id")
        if isinstance(raw_question_id, bool):
            raise PaperExportValidationError("试卷中包含无效的题目 ID。")
        if isinstance(raw_question_id, int):
            question_id = raw_question_id
        elif isinstance(raw_question_id, str) and raw_question_id.strip().isdigit():
            question_id = int(raw_question_id.strip())
        else:
            raise PaperExportValidationError("试卷中包含无效的题目 ID。")
        if question_id <= 0:
            raise PaperExportValidationError("试卷中包含无效的题目 ID。")
        if question_id in seen_question_ids:
            raise PaperExportValidationError("同一道题不能在一份试卷中重复出现。")
        seen_question_ids.add(question_id)
        normalized_items.append((item, question_id))

    questions_db = db.query(Question).filter(
        Question.id.in_(seen_question_ids)
    ).all()
    question_map = {question.id: question.to_dict(get_active_version_code()) for question in questions_db}
    refs_by_id = reference_payloads(db, questions_db)
    if seen_question_ids - set(question_map):
        raise PaperExportValidationError("试卷中包含已删除或不存在的题目。")

    questions_data = []
    for item, question_id in normalized_items:
        question_data = dict(question_map[question_id])
        try:
            overrides = paper_question_overrides(item)
        except ValueError as exc:
            raise PaperExportValidationError(str(exc)) from exc
        if "content_override" in overrides:
            question_data["content"] = overrides["content_override"]
        question_data["question_references"] = refs_by_id.get(question_id, [])
        question_data = export_reference_text(question_data)
        if item.get("figure_align"):
            question_data["figure_align"] = item.get("figure_align")
        if isinstance(item.get("figure_align_custom"), bool):
            question_data["figure_align_custom"] = item.get("figure_align_custom")
        if (
            isinstance(item.get("figure_size"), str)
            and item.get("figure_size") in FIGURE_SIZE_VALUES
        ):
            question_data["figure_size"] = item.get("figure_size")
        try:
            score = int(item.get("score", 5))
        except (TypeError, ValueError) as exc:
            raise PaperExportValidationError("试卷中包含无效的题目分值。") from exc
        export_item = {"question": question_data, "score": score}
        if "solution_space" in overrides:
            export_item["solution_space"] = overrides["solution_space"]
        if "solution_space_lines" in overrides:
            export_item["solution_space_lines"] = overrides["solution_space_lines"]
        if overrides.get("page_break_after"):
            export_item["page_break_after"] = True
        questions_data.append(export_item)
    return questions_data


def explain_latex_compile_error(log_text: str, tex_content: str) -> dict:
    """Explain one compile failure locally, then enrich it with the parse model."""
    diagnostic = build_local_latex_diagnostic(log_text, tex_content)
    parse_model = os.getenv("PREFER_PARSE_MODEL") or os.getenv(
        "DEEPSEEK_PARSE_MODEL", "deepseek-flash"
    )
    # A missing or stale AI setting must never hide the local compiler evidence.
    if diagnostic.get("kind") == "missing_glyph":
        diagnostic["ai_note"] = "缺字及公式写法已由本地编译日志诊断。"
        return diagnostic
    if diagnostic.get("kind") in {"missing_compiler", "compile_timeout"}:
        diagnostic["ai_note"] = "请先按本地检查步骤处理导出环境。"
        return diagnostic
    try:
        provider = resolve_text_provider(parse_model)
    except (ValueError, TypeError, KeyError):
        diagnostic["ai_note"] = "试卷拆解模型配置不可用，当前显示本地诊断结果。"
        return diagnostic
    if not provider.api_key:
        diagnostic["ai_note"] = "试卷拆解模型未配置，当前显示本地诊断结果。"
        return diagnostic

    system_prompt, user_prompt = build_latex_error_explanation_prompts(diagnostic)
    payload = {
        "model": provider.model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
        "max_tokens": 1200,
    }
    payload = apply_model_thinking_policy(
        payload,
        provider=provider,
        task="latex_diagnostic",
    )

    try:
        response = post_chat_completion(
            provider,
            payload,
            timeout=AI_REQUEST_TIMEOUT_SECONDS,
            provider_name=provider.provider_label,
        )
        raw_text = response.json()["choices"][0]["message"]["content"].strip()
        ai_value = parse_ai_json(raw_text)
        return merge_ai_latex_diagnostic(diagnostic, ai_value)
    except Exception:
        diagnostic["ai_note"] = "AI 暂时无法解释该错误，当前显示本地诊断结果。"
        return diagnostic


def _safe_export_title(title: str) -> str:
    return re.sub(r'[/\\?%*:|"<>]', "_", title.strip()) or "试卷"


# A single active group bounds XeLaTeX processes even when several tabs
# request archives at once. No session, request or ORM object enters a worker.
_bundle_slot = Lock()


def _compile_bundle(sources, image_paths):
    documents = [(name, sources[key]) for name, key in (
        ("试卷正文", "paper"), ("参考答案与解析", "answers"), ("答题卡", "answer_sheet")
    ) if sources.get(key)]
    compiled = {}
    workers = min(len(documents), max(1, os.cpu_count() or 1))
    with _bundle_slot, ThreadPoolExecutor(max_workers=workers, thread_name_prefix="paper-pdf") as pool:
        pending = []
        for name, source in documents:
            future = pool.submit(compile_tex_to_pdf, source, list(image_paths))
            pending.append((name, source, future))
            # Let a cache hit or an immediate local rejection complete before
            # starting another compiler. Actual XeLaTeX passes overlap.
            if len(pending) < len(documents):
                done, _ = wait([future], timeout=0.01)
                if done and (future.exception() or not future.result()[0]):
                    break
        # Keep archive order and the first failure independent of completion
        # order. Drain running jobs and their temporary directories on exit.
        try:
            for name, source, future in pending:
                pdf, log = future.result()
                if not pdf:
                    return None, (name, source, log)
                compiled[name] = pdf
        finally:
            for _, _, job in pending:
                job.cancel()
    return compiled, None


def create_paper_export_router(
    *,
    get_active_version_code: Callable[[], str],
    get_question_types: Callable[[], list],
    uploads_dir: str | Path,
    upload_url_prefix: str,
) -> APIRouter:
    """Use the application’s upload directory and its current curriculum for exports."""
    router = APIRouter()

    @router.get("/api/paper/export/preflight/{report_id}")
    def get_paper_export_preflight(report_id: str):
        """Read the bounded local audit snapshot associated with one export."""
        try:
            return {"status": "success", "preflight": read_export_preflight(report_id)}
        except (OSError, ValueError):
            return JSONResponse(content={"status": "error", "message": "导出预检记录不存在或已过期。"}, status_code=404)

    def prepare_latex_archive(payload: dict, db: Session, *, target: str):
        title = payload.get("title", "2026年高中数学模拟考试试卷")
        subtitle = payload.get("subtitle", "")
        paper_type = payload.get("paper_type", "exam")
        questions = prepare_paper_export_questions(
            payload.get("questions", []), db, get_active_version_code=get_active_version_code,
        )
        options = {
            "show_secret": payload.get("show_secret", True),
            "show_notice": payload.get("show_notice", True),
            "section_order": payload.get("section_order"),
            "question_types": get_question_types(),
            "answer_mode": _answer_mode(payload),
        }
        sources = {
            "paper": build_latex_document(
                title, subtitle, paper_type, questions, include_answers=False, **options,
            ),
            "answers": build_latex_document(
                title + " (参考答案与解析)", subtitle, paper_type, questions, include_answers=True, **options,
            ),
            "answer_sheet": build_answer_sheet_latex(title, subtitle, questions) if paper_type == "exam_19" else None,
        }
        preflight, image_paths = preflight_paper_export(
            questions, sources, target=target, uploads_dir=uploads_dir, upload_url_prefix=upload_url_prefix,
        )
        return title, sources, preflight, image_paths

    @router.post("/api/paper/export/tex")
    def export_paper_tex(payload: dict, db: Session = Depends(get_db)):
        """导出 LaTeX 源码 ZIP 压缩包"""
        try:
            title, sources, preflight, image_paths = prepare_latex_archive(payload, db, target="tex")
            zip_bytes = create_tex_zip_package(
                title, sources["paper"], sources["answers"], image_paths,
                answer_sheet_tex=sources["answer_sheet"], preflight_report=preflight,
            )

            safe_title = _safe_export_title(title)
            encoded_filename = quote(f"{safe_title}.zip")
            return Response(content=zip_bytes, media_type="application/zip", headers={
                "X-Export-Preflight-ID": preflight["id"],
                "Content-Disposition": f"attachment; filename=\"paper_export.zip\"; filename*=utf-8''{encoded_filename}"
            })
        except ExportPreflightError as e:
            return JSONResponse(content={"status": "error", "message": str(e), "preflight": e.report}, status_code=400)
        except PaperExportValidationError as e:
            return JSONResponse(content={"status": "error", "message": str(e)}, status_code=400)
        except Exception as e:
            return JSONResponse(content={"status": "error", "message": f"生成 LaTeX 源码失败: {str(e)}"}, status_code=500)

    @router.post("/api/paper/export/bundle")
    def export_paper_bundle(payload: dict, db: Session = Depends(get_db)):
        """一键导出合并全套 Zip 压缩包（包含 LaTeX 源码、相关插图以及已编译好的 PDF）"""
        try:
            title, sources, preflight, image_paths = prepare_latex_archive(payload, db, target="bundle")

            compiled, failure = _compile_bundle(sources, image_paths)
            if failure:
                name, source, compile_log = failure
                diagnostic = explain_latex_compile_error(compile_log, source)
                diagnostic["document"] = name
                return JSONResponse(content={
                    "status": "error", "message": f"{name}：{diagnostic['summary']}。未生成不完整归档。",
                    "diagnostic": diagnostic, "preflight": preflight,
                }, status_code=400)
            main_pdf_bytes = compiled["试卷正文"]
            ans_pdf_bytes = compiled["参考答案与解析"]
            answer_sheet_pdf_bytes = compiled.get("答题卡")

            zip_bytes = create_full_bundle_zip_package(
                title, sources["paper"], sources["answers"], image_paths,
                answer_sheet_tex=sources["answer_sheet"],
                main_pdf_bytes=main_pdf_bytes,
                ans_pdf_bytes=ans_pdf_bytes,
                answer_sheet_pdf_bytes=answer_sheet_pdf_bytes,
                preflight_report=preflight,
            )

            safe_title = _safe_export_title(title)
            filename = f"{safe_title}_全套归档.zip"
            encoded_filename = quote(filename)
            return Response(content=zip_bytes, media_type="application/zip", headers={
                "X-Export-Preflight-ID": preflight["id"],
                "Content-Disposition": f"attachment; filename=\"paper_bundle.zip\"; filename*=utf-8''{encoded_filename}"
            })
        except ExportPreflightError as e:
            return JSONResponse(content={"status": "error", "message": str(e), "preflight": e.report}, status_code=400)
        except PaperExportValidationError as e:
            return JSONResponse(content={"status": "error", "message": str(e)}, status_code=400)
        except Exception as e:
            return JSONResponse(content={"status": "error", "message": f"生成全套合并包失败: {str(e)}"}, status_code=500)

    @router.post("/api/paper/export/pdf")
    def export_paper_pdf(payload: dict, db: Session = Depends(get_db)):
        return _compile_paper_pdf(payload, db)

    @router.post("/api/paper/preview")
    def preview_paper_pdf(payload: dict, db: Session = Depends(get_db)):
        if not paper_pdf_preview.compile_slot.acquire(blocking=False):
            return JSONResponse({"message": "已有试卷正在更新预览。"}, status_code=429)
        try:
            return _compile_paper_pdf(payload, db, preview=True)
        finally:
            paper_pdf_preview.compile_slot.release()

    @router.get("/api/paper/preview/{preview_id}/pdf")
    def download_paper_preview(preview_id: str):
        try:
            pdf = paper_pdf_preview.get_pdf(preview_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="成品预览已过期，请刷新预览。") from None
        return Response(pdf, media_type="application/pdf", headers={"Cache-Control": "no-store"})

    @router.get("/api/paper/preview/{preview_id}/pages/{number}")
    def get_paper_preview_page(preview_id: str, number: int):
        try:
            image = paper_pdf_preview.render_page(preview_id, number)
        except (KeyError, IndexError):
            raise HTTPException(status_code=404, detail="页面不存在或成品预览已过期。") from None
        return Response(image, media_type="image/png", headers={"Cache-Control": "no-store"})

    def _compile_paper_pdf(payload: dict, db: Session, *, preview=False):
        try:
            title = payload.get("title", "2026年高中数学模拟考试试卷")
            subtitle = payload.get("subtitle", "")
            paper_type = payload.get("paper_type", "exam_19")
            target = "paper" if preview else payload.get("target", "paper")
            include_answers = not preview and target != "sheet" and (
                target == "answers" or payload.get("include_answers") is True
            )
            show_secret = payload.get("show_secret", True)
            show_notice = payload.get("show_notice", True)
            questions_input = payload.get("questions", [])
            questions_data = prepare_paper_export_questions(
                questions_input, db, get_active_version_code=get_active_version_code,
            )

            if target == "sheet":
                tex_content = build_answer_sheet_latex(title, subtitle, questions_data)
            else:
                tex_content = build_latex_document(
                    title + " (参考答案与解析)" if include_answers else title,
                    subtitle, paper_type, questions_data, include_answers=include_answers,
                    answer_mode=_answer_mode(payload) if include_answers else None,
                    show_secret=show_secret, show_notice=show_notice,
                    question_types=get_question_types(), section_order=payload.get("section_order"),
                )

            document_key = "answer_sheet" if target == "sheet" else ("answers" if include_answers else "paper")
            preflight, image_paths = preflight_paper_export(
                questions_data,
                {document_key: tex_content},
                target="pdf", uploads_dir=uploads_dir, upload_url_prefix=upload_url_prefix,
                persist=not preview,
            )
            pdf_bytes, log_or_err = compile_tex_to_pdf(tex_content, image_paths)

            if pdf_bytes:
                if preview:
                    return paper_pdf_preview.publish(pdf_bytes)
                filename_prefix = "sheet" if target == "sheet" else document_key
                filename = f"{filename_prefix}_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
                return Response(content=pdf_bytes, media_type="application/pdf", headers={
                    "X-Export-Preflight-ID": preflight["id"],
                    "Content-Disposition": f'inline; filename="{filename}"'
                })
            else:
                explain = build_local_latex_diagnostic if preview else explain_latex_compile_error
                diagnostic = explain(log_or_err, tex_content)
                diagnostic["document"] = "答题卡" if target == "sheet" else ("参考答案与解析" if include_answers else "试卷正文")
                return JSONResponse(
                    content={
                        "status": "error",
                        "message": diagnostic.get("summary", "PDF 编译失败"),
                        "diagnostic": diagnostic,
                        "preflight": preflight,
                    },
                    status_code=400,
                )
        except ExportPreflightError as e:
            return JSONResponse(content={"status": "error", "message": str(e), "preflight": e.report}, status_code=400)
        except (PaperExportValidationError, ValueError) as e:
            return JSONResponse(content={"status": "error", "message": str(e)}, status_code=400)
        except Exception as e:
            return JSONResponse(content={"status": "error", "message": f"编译 PDF 异常: {str(e)}"}, status_code=500)

    @router.get("/api/runtime/pandoc/status")
    def get_pandoc_runtime_status():
        """Report whether Word-native formula conversion is currently available."""
        install_state = PANDOC_INSTALL_MANAGER.snapshot()
        if install_state.get("status") in {"queued", "downloading", "verifying"}:
            return {"status": "success", "pandoc": install_state}
        return {"status": "success", "pandoc": pandoc_status()}

    @router.post("/api/runtime/pandoc/install")
    def install_pandoc_runtime(source: str = "auto"):
        """Start or join the single verified app-local Pandoc installation task."""
        try:
            state = PANDOC_INSTALL_MANAGER.ensure(source)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"status": "error", "message": str(exc)})
        status_code = 200 if state.get("status") == "ready" else 202
        return JSONResponse(
            status_code=status_code,
            content={"status": "success", "pandoc": state},
        )

    @router.post("/api/runtime/pandoc/install/{task_id}/stop")
    def stop_pandoc_download(task_id: str):
        state = PANDOC_INSTALL_MANAGER.stop_download(task_id)
        if state is None:
            return JSONResponse(status_code=404, content={"status": "error", "message": "原下载任务已结束。"})
        return {"status": "success", "pandoc": state}

    @router.get("/api/runtime/pandoc/install/{task_id}")
    def get_pandoc_install_status(task_id: str):
        state = PANDOC_INSTALL_MANAGER.snapshot()
        if not state.get("task_id") or state.get("task_id") != task_id:
            return JSONResponse(
                status_code=404,
                content={"status": "error", "message": "Pandoc 安装任务不存在或已过期。"},
            )
        return {"status": "success", "pandoc": state}

    @router.post("/api/paper/export/word")
    def export_paper_word(payload: dict, db: Session = Depends(get_db)):
        """导出学生卷和所选答案稿，也兼容单个 Word 文档请求。"""
        try:
            title = payload.get("title", "2026年高中数学模拟考试试卷")
            subtitle = payload.get("subtitle", "")
            paper_type = payload.get("paper_type", "exam")
            show_secret = payload.get("show_secret", True)
            show_notice = payload.get("show_notice", True)
            questions_input = payload.get("questions", [])
            as_single_docx = bool(payload.get("as_single_docx", False))
            include_answers = payload.get("include_answers") is True
            answer_mode = _answer_mode(payload)
            questions_data = prepare_paper_export_questions(
                questions_input, db, get_active_version_code=get_active_version_code,
            )

            safe_title = _safe_export_title(title)
            options = {
                "show_secret": show_secret,
                "show_notice": show_notice,
                "uploads_dir": uploads_dir,
                "question_types": get_question_types(),
                "section_order": payload.get("section_order"),
                "answer_mode": answer_mode,
            }

            if as_single_docx:
                docx_bytes, diagnostics = build_word_document(
                    title, subtitle, paper_type, questions_data, include_answers=include_answers, **options,
                )
                suffix = answer_docx_suffix(answer_mode) if include_answers else ""
                filename = f"{safe_title}{suffix}.docx"
                encoded_filename = quote(filename)
                return Response(
                    content=docx_bytes,
                    media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={
                        "Content-Disposition": f"attachment; filename=\"paper.docx\"; filename*=utf-8''{encoded_filename}",
                        "X-Word-Native-Formulas": str(diagnostics.get("native_formulas", 0)),
                        "X-Word-Fallback-Formulas": str(diagnostics.get("fallback_formulas", 0)),
                        "X-Word-Failed-Formulas": str(diagnostics.get("failed_formulas", 0)),
                        "X-Word-Missing-Images": str(diagnostics.get("missing_images", 0)),
                        "X-Word-Answer-Card-Omitted": "1" if diagnostics.get("answer_card_omitted") else "0",
                    },
                )

            main_docx, main_diag = build_word_document(
                title, subtitle, paper_type, questions_data, include_answers=False, **options,
            )
            ans_docx, ans_diag = build_word_document(
                title, subtitle, paper_type, questions_data, include_answers=True, **options,
            )

            zip_bytes = create_word_bundle_zip(title, main_docx, ans_docx, answer_mode=answer_mode)
            filename = f"{safe_title}_Word打包.zip"
            encoded_filename = quote(filename)
            return Response(
                content=zip_bytes,
                media_type="application/zip",
                headers={
                    "Content-Disposition": f"attachment; filename=\"paper_word_bundle.zip\"; filename*=utf-8''{encoded_filename}",
                    "X-Word-Native-Formulas": str(main_diag.get("native_formulas", 0) + ans_diag.get("native_formulas", 0)),
                    "X-Word-Fallback-Formulas": str(main_diag.get("fallback_formulas", 0) + ans_diag.get("fallback_formulas", 0)),
                    "X-Word-Failed-Formulas": str(main_diag.get("failed_formulas", 0) + ans_diag.get("failed_formulas", 0)),
                    "X-Word-Missing-Images": str(main_diag.get("missing_images", 0) + ans_diag.get("missing_images", 0)),
                    "X-Word-Answer-Card-Omitted": "1" if main_diag.get("answer_card_omitted") else "0",
                },
            )
        except PaperExportValidationError as e:
            return JSONResponse(
                content={"status": "error", "message": str(e)}, status_code=400
            )
        except Exception as e:
            return JSONResponse(
                content={"status": "error", "message": f"生成 Word 试卷包失败: {str(e)}"},
                status_code=500,
            )

    return router

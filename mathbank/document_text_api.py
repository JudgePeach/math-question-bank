"""Single-source HTTP routes and the shared, bounded text paper worker."""

import copy
import json
import os
import re
import uuid
from pathlib import Path
from typing import Callable, List

from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import JSONResponse
from PIL import Image

from mathbank.ai_http import post_chat_completion
from mathbank.ai_knowledge_points import annotate_ai_knowledge_points, load_ai_knowledge_catalog
from mathbank.ai_providers import apply_model_thinking_policy, resolve_text_provider
from mathbank.asset_security import (
    MAX_SINGLE_IMAGE_BYTES, InvalidImageError, UploadTooLargeError, normalize_raster_image, read_stream_limited,
)
from mathbank.content_locks import lock_visible_math, reconcile_visible_math
from mathbank.formula_notices import separate_formula_notices
from mathbank.import_review import make_source_review_advisory
from mathbank.markdown_helper import (
    MAX_MARKDOWN_BYTES, decode_and_prepare_markdown, map_markdown_question_images,
    markdown_image_references, prepare_markdown_question_for_storage, prepare_markdown_source,
)
from mathbank.paper_parse import (
    PAPER_SPLIT_TIMEOUT_SECONDS, finalize_source_answers, parse_paper_completion, validate_import_knowledge,
)
from mathbank.prompts import build_import_parse_system_prompt
from mathbank.question_assets import image_reference_spans, markdown_literal_ranges
from mathbank.task_manager import TaskCancelled
from mathbank.tex_project import (
    IMAGE_EXTENSIONS, check_standalone_tex, prepare_tex_project, read_project,
)
from mathbank.tex_helper import (
    MAX_TEX_BYTES, decode_and_prepare_tex, prepare_tex_source, tex_asset_basename, tex_asset_references_match,
)

_INCLUDE_GRAPHICS = re.compile(r"\\includegraphics\*?\s*(?:\[[^\]]*\]\s*)?\{\s*([^{}]+?)\s*\}")


def _map_project_images(question, mapping, diagnostics):
    """Keep distinct chapter paths and answer anchors, even with equal basenames."""
    paths = []
    for field in ("content", "answer_markdown"):
        value = question.get(field) or ""
        commands = {match.span(1): match.span() for match in _INCLUDE_GRAPHICS.finditer(value)}
        output, cursor = [], 0
        for start, end, reference in image_reference_spans(value, local_only=False):
            path = mapping.get(reference)
            if not path:
                diagnostics.setdefault("unmapped_images", []).append(reference)
                continue
            paths.append(path)
            replacement = path
            if (start, end) in commands:
                start, end = commands[start, end]
                replacement = f"![插图]({path})"
            output.extend((value[cursor:start], replacement))
            cursor = end
        output.append(value[cursor:])
        question[field] = "".join(output)
    question["image_paths"] = list(dict.fromkeys(paths))
    for reference in question.get("referenced_images", []):
        if mapping.get(str(reference)) not in paths:
            diagnostics.setdefault("unassigned_source_images", []).append(str(reference))


def _assign_source_graphics(parsed_questions, source_format, tex_diagnostics):
    if tex_diagnostics.get("tex_project"):
        visible = {path for q in parsed_questions for field in ("content", "answer_markdown")
                   for _, _, path in image_reference_spans(q.get(field, ""), local_only=False)}
        tex_diagnostics["unassigned_source_images"] = [
            ref for ref in tex_diagnostics.get("referenced_graphics", []) if ref not in visible]
        return
    for graphic_ref in tex_diagnostics.get("referenced_graphics", []):
        graphic_ref = str(graphic_ref)
        candidates = []
        for question in parsed_questions:
            content_graphics = (markdown_image_references(
                question.get("content", "") + "\n" + question.get("answer_markdown", ""),
            ) if source_format == "markdown" else _INCLUDE_GRAPHICS.findall(question.get("content", "")))
            question_refs = content_graphics + [
                str(value) for value in question.get("referenced_images", [])
            ]
            if any(tex_asset_references_match(graphic_ref, value) for value in question_refs):
                candidates.append(question)
        if len(candidates) == 1 and not any(
            tex_asset_references_match(graphic_ref, existing)
            for existing in candidates[0]["referenced_images"]
        ):
            candidates[0]["referenced_images"].append(graphic_ref)
        elif not candidates:
            tex_diagnostics.setdefault("unassigned_source_images", []).append(graphic_ref)


def _prepare_source_text_and_images(parsed_questions, paper_title, image_mapping, source_format, tex_diagnostics):
    _assign_source_graphics(parsed_questions, source_format, tex_diagnostics)
    project = tex_diagnostics.get("tex_project")
    # Translate referenced_images to server paths
    for q in parsed_questions:
        # 智能提取出处双重保险：AI 提取优先，若 AI 未提取则尝试正则从 content 中提取
        extracted_source = q.get("source")
        content_str = q.get("content", "")

        # 正则匹配题干开头形如 "10. (2019·全国·高考真题)已知..." 的出处
        # group(1): 题号前缀, group(2): 左括号, group(3): 出处内容, group(4): 右括号
        prefix_match = re.match(r'^(\s*(?:\d+[\.、\s]*)?)([\(（])([^\(（\)）\s]{4,})([\)）])', content_str)
        if prefix_match and re.fullmatch(
                r"(?=[^()]{1,80}$)(?=.*(?:高考|真题|模拟|联考|调研|统考|期[中末]|月考|[一二三]模|竞赛|试卷|[卷校]$))"
                r"[\u3400-\u9fffA-Za-z0-9ⅠⅡⅢ·•.、，—_-]+", prefix_match[3]):
            if not extracted_source:
                extracted_source = prefix_match.group(3).strip()
            # 剔除题干中的出处括号及前面的题号前缀，保持题干纯净
            to_remove = prefix_match.group(1) + prefix_match.group(2) + prefix_match.group(3) + prefix_match.group(4)
            content_str = content_str.replace(to_remove, "", 1).strip()
            # 移除可能残存的开头符号（如句点或顿号）
            content_str = re.sub(r'^[\s、\.．]+', '', content_str)
            q["content"] = content_str

        q["source"] = (extracted_source or paper_title).strip()

        # Clean up double-escaped literal \n in fields
        for field in ["content", "answer_markdown"]:
            if field in q and isinstance(q[field], str):
                text = q[field]
                # Replace literal "\n" safely using negative lookahead (so it doesn't touch commands like \normalsize or \nabla)
                if source_format == "tex":
                    text = re.sub(r'\\n(?![a-zA-Z])', '\n', text)
                q[field] = text

        if source_format == "markdown":
            map_markdown_question_images(q, image_mapping, tex_diagnostics)
            prepare_markdown_question_for_storage(q, tex_diagnostics)
            continue

        if project:
            _map_project_images(q, image_mapping, tex_diagnostics)
            continue

        # Map images
        mapped_images = []
        ref_imgs = q.get("referenced_images", [])
        for ref_name in ref_imgs:
            ref_name = str(ref_name)
            # Direct match or fuzzy match
            found_path = None
            for orig_name, serv_path in image_mapping.items():
                if tex_asset_references_match(ref_name, orig_name):
                    found_path = serv_path
                    break
            if found_path:
                if found_path not in mapped_images:
                    mapped_images.append(found_path)
                q["content"] = _INCLUDE_GRAPHICS.sub(
                    lambda match: (
                        f"![插图]({found_path})"
                        if tex_asset_references_match(ref_name, match.group(1))
                        else match.group(0)
                    ),
                    q["content"],
                )
            else:
                tex_diagnostics.setdefault("unmapped_images", []).append(str(ref_name))

        q["image_paths"] = mapped_images

        # If AI didn't map it in content text but referenced it, append it to content
        for img_path in mapped_images:
            if img_path not in q["content"]:
                q["content"] += f"\n\n![插图]({img_path})\n\n"

    unmapped_images = sorted(set(tex_diagnostics.get("unmapped_images", [])))
    unassigned_images = sorted(set(tex_diagnostics.get("unassigned_source_images", [])))
    tex_diagnostics["unmapped_images"] = unmapped_images
    tex_diagnostics["unassigned_source_images"] = unassigned_images
    if unmapped_images:
        tex_diagnostics.setdefault("warnings", []).append(
            f"以下 {'Markdown' if source_format == 'markdown' else 'TeX'} 配图未找到同名上传文件：" + "、".join(unmapped_images[:8])
        )
    if unassigned_images:
        tex_diagnostics.setdefault("warnings", []).append(
            "以下配图未能确定所属题目：" + "、".join(unassigned_images[:8])
        )


def create_document_text_router(
    *, get_current_curriculum: Callable[[], dict], uploads_dir: str | Path, upload_url_prefix: str,
) -> APIRouter:
    router = APIRouter()

    @router.post("/api/upload/tex-source")
    def upload_tex_source(file: UploadFile = File(...)):
        """Decode and inspect a single TeX source file without executing it."""
        filename = file.filename or ""
        if not filename.lower().endswith(".tex"):
            return JSONResponse(
                content={"status": "error", "message": "上传文件格式不正确，必须为 .tex 格式！"},
                status_code=400,
            )
        try:
            content = read_stream_limited(file.file, MAX_TEX_BYTES)
            result = decode_and_prepare_tex(content)
            return {
                "status": "success",
                "source": result["source"],
                "title": result["title"],
                "diagnostics": result["diagnostics"],
            }
        except UploadTooLargeError:
            return JSONResponse(
                content={"status": "error", "message": f"TeX 文件过大，请上传 {MAX_TEX_BYTES // (1024 * 1024)}MB 以内的单文件试卷源码！"},
                status_code=413,
            )
        except ValueError as exc:
            return JSONResponse(content={"status": "error", "message": str(exc)}, status_code=400)

    @router.post("/api/upload/markdown-source")
    def upload_markdown_source(file: UploadFile = File(...)):
        """Decode a bounded Markdown source without reading its linked assets."""
        if not (file.filename or "").lower().endswith(".md"):
            return JSONResponse(
                content={"status": "error", "message": "上传文件格式不正确，必须为 .md 格式！"},
                status_code=400,
            )
        try:
            result = decode_and_prepare_markdown(read_stream_limited(file.file, MAX_MARKDOWN_BYTES))
            return {
                "status": "success",
                "source": result["source"],
                "title": result["title"],
                "diagnostics": result["diagnostics"],
            }
        except UploadTooLargeError:
            return JSONResponse(
                content={"status": "error", "message": f"Markdown 文件过大，请上传 {MAX_MARKDOWN_BYTES // (1024 * 1024)}MB 以内的单文件试卷源码！"},
                status_code=413,
            )
        except ValueError as exc:
            return JSONResponse(content={"status": "error", "message": str(exc)}, status_code=400)

    @router.post("/api/upload/batch")
    def upload_batch_images(files: List[UploadFile] = File(...)):
        try:
            if not files or len(files) > 20:
                return JSONResponse(
                    content={"status": "error", "message": "配图数量必须为 1 至 20 张。"},
                    status_code=400,
                )
            validated = []
            total_bytes = 0
            seen_names: set[str] = set()
            for file in files:
                original_name = tex_asset_basename(file.filename or "image") or "image"
                normalized_name = original_name.casefold()
                if normalized_name in seen_names:
                    raise ValueError(f"存在重名配图 {original_name}，请保留一张或先重命名。")
                seen_names.add(normalized_name)
                try:
                    raw = read_stream_limited(file.file, MAX_SINGLE_IMAGE_BYTES)
                except UploadTooLargeError as exc:
                    raise ValueError(f"图片 {original_name} 超过 {MAX_SINGLE_IMAGE_BYTES // (1024 * 1024)}MB。") from exc
                total_bytes += len(raw)
                if total_bytes > 50 * 1024 * 1024:
                    raise ValueError("配图总大小不能超过 50MB。")
                try:
                    normalized = normalize_raster_image(raw)
                except InvalidImageError as exc:
                    raise ValueError(f"图片 {original_name} 不是安全的栅格图片。") from exc
                validated.append((original_name, normalized))

            mapping = {}
            for original_name, normalized in validated:
                filename = f"{uuid.uuid4().hex}{normalized.extension}"
                filepath = os.path.join(uploads_dir, filename)
                with open(filepath, "wb") as f:
                    f.write(normalized.data)
                relative_path = f"/{upload_url_prefix}/{filename}"
                mapping[original_name] = relative_path

            return {
                "status": "success",
                "mapping": mapping
            }
        except (ValueError, OSError, Image.DecompressionBombError) as e:
            return JSONResponse(
                content={"status": "error", "message": f"批量图片上传失败: {str(e)}"},
                status_code=400
            )

    @router.post("/api/ai/parse-paper")
    def ai_parse_paper(
        latex_content: str = Form(...),
        paper_title: str = Form(""),
        image_mapping_json: str = Form("{}"),
        generate_answers: str = Form("false"),
        source_format: str = Form("tex"),
    ):
        if source_format not in ("tex", "markdown"):
            return JSONResponse(
                content={"status": "error", "message": "源码格式仅支持 tex 或 markdown。"},
                status_code=400,
            )
        try:
            image_mapping = json.loads(image_mapping_json)
            if not isinstance(image_mapping, dict):
                image_mapping = {}
        except Exception:
            image_mapping = {}

        try:
            tex_result = (prepare_markdown_source(latex_content) if source_format == "markdown"
                          else prepare_tex_source(latex_content))
            return parse_text_paper(tex_result, source_format, paper_title, image_mapping, get_current_curriculum)
        except MissingParseKey as exc:
            return JSONResponse(content={"status": "error", "message": str(exc)}, status_code=400)
        except Exception as e:
            return JSONResponse(
                content={
                    "status": "error", "message": f"试卷解析失败: {str(e)}",
                    "tex_diagnostics": locals().get("tex_result", {}).get("diagnostics", {}),
                },
                status_code=500
            )

    return router


class MissingParseKey(ValueError):
    pass


def parse_text_paper(tex_result, source_format, paper_title, image_mapping, get_current_curriculum,
                     check_cancelled=lambda: None):
    """Run the same formula locks, prompts and review for both import paths."""
    parse_model = os.getenv("PREFER_PARSE_MODEL") or os.getenv("DEEPSEEK_PARSE_MODEL", "deepseek-flash")
    provider = resolve_text_provider(parse_model)
    api_key = provider.api_key
    model_name = provider.model_name
    provider_name = provider.provider_label

    if not api_key:
        raise MissingParseKey(f"未配置对应的 API Key ({provider.credential_label})，无法智能拆解试卷！请在工作台右上角设置面板进行配置。")

    tex_diagnostics = tex_result["diagnostics"]
    model_source, math_locks = lock_visible_math(
        tex_result["model_source"],
        ("MD_" if source_format == "markdown" else "TEX_") + uuid.uuid4().hex[:16],
        literal_ranges=(markdown_literal_ranges(tex_result["model_source"])
                        if source_format == "markdown" else ()),
    )
    from mathbank.import_integrity import ImportIntegrity
    integrity = ImportIntegrity(tex_result["model_source"], kind=source_format)
    tex_diagnostics["math_locks_created"] = len(math_locks)
    if not paper_title.strip() and tex_result["title"]:
        paper_title = tex_result["title"]

    curriculum = copy.deepcopy(get_current_curriculum())
    knowledge_catalog = load_ai_knowledge_catalog()
    system_instructions = build_import_parse_system_prompt(curriculum, source_format, knowledge_catalog)

    max_output_tokens = 65536

    data = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system_instructions},
            {"role": "user", "content": model_source}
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

    check_cancelled()
    response = post_chat_completion(
        provider,
        data,
        timeout=PAPER_SPLIT_TIMEOUT_SECONDS,
        provider_name=provider_name,
    )

    check_cancelled()
    parsed_questions = parse_paper_completion(
        response.json(), diagnostics=tex_diagnostics,
    )
    validate_import_knowledge(parsed_questions, curriculum, diagnostics=tex_diagnostics)
    lock_report = reconcile_visible_math(
        parsed_questions, math_locks, tex_result["model_source"],
        tex_comments=source_format != "markdown",
    )
    previous_warnings = list(tex_diagnostics.get("warnings", []))
    tex_diagnostics.update(lock_report)
    tex_diagnostics["warnings"] = previous_warnings + lock_report.get("warnings", [])
    finalize_source_answers(parsed_questions, tex_result["model_source"])
    tex_diagnostics["source_review_count"] = sum(
        bool(q.get("source_review", {}).get("required")) for q in parsed_questions
    )
    tex_diagnostics["question_count_actual"] = len(parsed_questions)
    estimated_count = tex_diagnostics.get("question_count_estimate", 0)
    if estimated_count and estimated_count != len(parsed_questions):
        tex_diagnostics.setdefault("warnings", []).append(
            f"源码约识别到 {estimated_count} 道题，但模型返回 {len(parsed_questions)} 道，请重点核对是否漏题或误拆。"
        )

    integrity.prepare(parsed_questions, tex_diagnostics)
    _prepare_source_text_and_images(parsed_questions, paper_title, image_mapping, source_format, tex_diagnostics)
    for question in parsed_questions:
        annotate_ai_knowledge_points(question, knowledge_catalog)
    separate_formula_notices(parsed_questions)
    integrity.finish(parsed_questions, tex_diagnostics)
    make_source_review_advisory(parsed_questions, tex_diagnostics)
    return {
        "status": "success",
        "questions": parsed_questions,
        "tex_diagnostics": tex_diagnostics,
        "source_format": source_format,
    }


def _prepare_upload(content, document_type):
    if document_type == "markdown":
        return decode_and_prepare_markdown(content), {}
    if document_type == "tex":
        prepared = decode_and_prepare_tex(content)
        check_standalone_tex(prepared["source"])
        return prepared, {}

    files = read_project(content, markdown=document_type == "markdown_project")
    if document_type == "markdown_project":
        sources = [name for name in files if name.lower().endswith(".md")]
        if len(sources) != 1:
            raise ValueError("每卷只支持一个 Markdown 文件。")
        return decode_and_prepare_markdown(files[sources[0]]), {
            name: raw for name, raw in files.items() if name.lower().endswith(IMAGE_EXTENSIONS)
        }
    return prepare_tex_project(files)


def run_text_parsing_task(task_id, content, filename, document_type, paper_title, *,
                          tasks, get_curriculum, temp_upload_dir, upload_url_prefix, delete_temp_assets):
    assets = []
    diagnostics = {}
    try:
        tasks.check_cancelled(task_id)
        tasks.update(task_id, status="extracting_text", progress=15, log="正在检查源码、引用和配图…")
        prepared, images = _prepare_upload(content, document_type)
        diagnostics = prepared["diagnostics"]
        source_format = "markdown" if document_type.startswith("markdown") else "tex"
        diagnostics["source_format"] = source_format
        title = prepared["title"] or paper_title or Path(filename).stem
        if not prepared["model_source"].strip():
            raise ValueError("展开后没有可拆题的正文，请检查主文件和子文件。")
        if len(images) > 20:
            raise ValueError("每卷最多支持 20 张配图。")
        mapping = {}
        for name, raw in images.items():
            tasks.check_cancelled(task_id)
            normalized = normalize_raster_image(raw)
            image_name = f"text_{task_id}_{uuid.uuid4().hex}{normalized.extension}"
            path = Path(temp_upload_dir) / image_name
            with path.open("xb") as handle:
                assets.append(f"/{upload_url_prefix}/tmp/{image_name}")
                handle.write(normalized.data)
            mapping[name] = assets[-1]
        if mapping:
            diagnostics["warnings"] = [message for message in diagnostics["warnings"]
                                        if not message.startswith("检测到配图引用，请")]
        tasks.check_cancelled(task_id)
        tasks.update(task_id, status="parsing_text", progress=45, temp_assets=list(assets),
                     log=f"正在拆分《{title}》并核对公式…")
        result = parse_text_paper(prepared, source_format, title, mapping, get_curriculum,
                                  check_cancelled=lambda: tasks.check_cancelled(task_id))
        if tasks.complete(task_id, log="拆题完成，请逐题核对。", data=result["questions"],
                          diagnostics=diagnostics, paper_title=title, temp_assets=list(assets)):
            return
    except TaskCancelled:
        pass
    except Exception as exc:
        message = "无法读写工程文件，请检查文件和存储空间。" if isinstance(exc, OSError) else str(exc)
        tasks.fail(task_id, f"文本拆题失败：{message}", diagnostics=diagnostics, temp_assets=[])
    if assets:
        delete_temp_assets(assets)

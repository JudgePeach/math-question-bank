"""Opt-in local file export using the same paper builders, without saving a paper or calling AI."""
from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
import re
import tempfile
from typing import Literal
import zipfile

from pydantic import Field

from mathbank import mcp_workspace as workspace
from mathbank.asset_security import MAX_NORMALIZED_IMAGE_BYTES, resolve_upload_asset
from mathbank.mcp_intake import Token
from mathbank.mcp_paper_drafts import PaperInput, draft_input, read_selection
from mathbank.mcp_workspace import WorkspaceError
from mathbank.tiered_storage import readable_path


class ExportPaper(PaperInput):
    title: str | None = Field(None, min_length=1, max_length=80, description="直接选题时必填。用 draft_id 时沿用暂存标题")
    draft_id: Token | None = Field(None, description="stage_paper 的暂存编号，只可与 format、edition 同用")
    format: Literal["word", "pdf", "tex", "bundle"] = Field("word", description="Word、PDF、TeX 源码 ZIP 或 PDF 与源码归档")
    edition: Literal["student", "teacher", "answers_only", "both"] = Field(
        "student", description="默认学生卷。教师卷含题目和答案。单独答案省略题干。both 同时提供学生卷和教师卷。")


EXPORT_TOOLS = {
    "export_paper": (ExportPaper, "把选定题目导出为本机 Word、PDF 或 ZIP。按网页规则分题型，同题型保持输入顺序。仅在用户要求时提供答案。不保存试卷记录。"),
}


def _snapshot(args, reader_factory):
    from mathbank.question_references import export_reference_text

    with reader_factory(include_reference_images=False) as reader:
        data, types = read_selection(reader, args, profile="evidence", max_score=1000)
        uploads, prefix = reader.uploads_dir, reader.uploads_url_prefix
    for entry in data:
        entry["question"] = export_reference_text(entry["question"])
    return data, types, uploads, prefix


def _prepare_images(data, args, uploads, prefix, destination):
    """Snapshot the role-bound rasters outside the SQLite transaction. No cache restoration."""
    roles = {"content", "answer"}
    if args.edition == "student":
        roles = {"content"}
    elif args.edition == "answers_only":
        roles = {"answer"}
    copied, total = set(), 0
    for entry in data:
        q = entry["question"]
        q["image_paths"] = []
        for asset in q.pop("assets"):
            url = asset["url"]
            if not roles.intersection(asset["roles"]):
                continue
            if not url or asset["status"] != "available":
                raise WorkspaceError(f"网页题号 #{q['seq_num']} 的配图不可用，请检查原图和资料盘。")
            q["image_paths"].append(url)
            if url in copied:
                continue
            path = resolve_upload_asset(url, uploads_dir=uploads, url_prefix=prefix, require_file=False)
            target = destination / path.relative_to(uploads)
            blob = workspace.read_file(readable_path(path), MAX_NORMALIZED_IMAGE_BYTES)
            total += len(blob)
            if total > workspace.MAX_DATA:
                raise WorkspaceError("本卷配图过大，请分批导出。")
            target.parent.mkdir(parents=True, exist_ok=True)
            workspace.write_new(target, blob)
            copied.add(url)
        # Exclude private review text and any irrelevant answer fallback data
        # before the student-only builders run.
        q.pop("review", None)
        if args.edition == "student":
            q["answer_markdown"] = ""
            q["answer_tikz_assets"] = []


def _word(args, data, types, uploads, cancelled):
    from mathbank.word_export_helper import build_word_document, create_word_bundle_zip

    docs, counts = [], {}
    for include in ((False, True) if args.edition == "both" else (args.edition != "student",)):
        if cancelled():
            raise WorkspaceError("已取消导出。")
        doc, diagnostics = build_word_document(
            args.title, args.subtitle, args.paper_type, data, include_answers=include,
            answer_mode="answers_only" if args.edition == "answers_only" else "with_questions",
            show_secret=args.show_secret, show_notice=args.show_notice,
            question_types=types, uploads_dir=uploads,
        )
        for field in ("native_formulas", "fallback_formulas", "failed_formulas", "missing_images"):
            counts[field] = counts.get(field, 0) + diagnostics.get(field, 0)
        if counts["failed_formulas"] or counts["missing_images"]:
            raise WorkspaceError("Word 有未转换的公式或缺图，未发布文件。请检查本机 Pandoc、公式和插图。")
        if diagnostics.get("answer_card_omitted"):
            counts["answer_card_omitted"] = True
        docs.append(doc)
    if len(docs) == 2:
        return create_word_bundle_zip(args.title, *docs, answer_mode="with_questions"), ".zip", counts
    return docs[0], ".docx", counts


def _latex(args, data, types, uploads, prefix, cancelled):
    from mathbank import paper_helper as paper
    from mathbank.export_preflight import ExportPreflightError, preflight_paper_export
    from mathbank.content_sources import content_source_export_files

    title = paper._escape_paper_type_label(args.title)
    subtitle = paper._escape_paper_type_label(args.subtitle)
    sources = {}
    if args.edition in ("student", "both"):
        sources["paper"] = paper.build_latex_document(
            title, subtitle, args.paper_type, data, include_answers=False, show_secret=args.show_secret,
            show_notice=args.show_notice, question_types=types)
    if args.edition != "student":
        sources["answers"] = paper.build_latex_document(
            title + " (参考答案与解析)", subtitle, args.paper_type, data, include_answers=True,
            answer_mode="answers_only" if args.edition == "answers_only" else "with_questions",
            show_secret=args.show_secret, show_notice=args.show_notice, question_types=types)
    if args.paper_type == "exam_19" and "paper" in sources and args.format in ("bundle", "tex"):
        sources["answer_sheet"] = paper.build_answer_sheet_latex(title, subtitle, data)
    try:
        report, images = preflight_paper_export(data, sources, target=args.format,
                                                uploads_dir=uploads, upload_url_prefix=prefix, persist=False)
    except ExportPreflightError:
        raise WorkspaceError("试卷配图预检失败，请检查原题图片及引用。") from None
    pdfs = {}
    if args.format != "tex":
        for key, source in sources.items():
            if cancelled():
                raise WorkspaceError("已取消导出。")
            pdf, _ = paper.compile_tex_to_pdf(source, images)
            if not pdf:
                raise WorkspaceError("PDF 编译失败，请检查本机 XeLaTeX 和题目公式，或改导出 TeX 源码。")
            pdfs[key] = pdf
    stats = {"preflight": report["status"], "images": len(images)}
    if args.format == "pdf":
        if len(pdfs) == 1:
            return next(iter(pdfs.values())), ".pdf", stats
        out = BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("试卷正文.pdf", pdfs["paper"])
            archive.writestr("参考答案与解析.pdf", pdfs["answers"])
            for filename, content in content_source_export_files().items():
                archive.writestr(filename, content)
        return out.getvalue(), ".zip", stats
    params = dict(answer_sheet_tex=sources.get("answer_sheet"), preflight_report=report)
    main_key = "paper" if "paper" in sources else "answers"
    other_key = "answers" if args.edition == "both" else None
    if args.format == "bundle":
        params.update(main_pdf_bytes=pdfs[main_key], ans_pdf_bytes=pdfs.get(other_key),
                      answer_sheet_pdf_bytes=pdfs.get("answer_sheet"))
        pack = paper.create_full_bundle_zip_package
    else:
        pack = paper.create_tex_zip_package
    return pack(args.title, sources[main_key], sources.get(other_key), images, **params), ".zip", stats


def export_paper(args, reader_factory, cancelled):
    if args.draft_id:
        if args.model_fields_set - {"draft_id", "format", "edition"}:
            raise WorkspaceError("按暂存编号导出时只能另选 format 和 edition，请勿混入其他选题或版式。")
        paper = draft_input(args.draft_id)
        args = ExportPaper(**paper.model_dump(), format=args.format, edition=args.edition)
    data, types, uploads, prefix = _snapshot(args, reader_factory)
    try:
        with tempfile.TemporaryDirectory(prefix="mb-export-") as tmp:
            destination = Path(tmp)
            _prepare_images(data, args, uploads, prefix, destination)
            if args.format == "word":
                blob, ext, diagnostics = _word(args, data, types, destination, cancelled)
            else:
                blob, ext, diagnostics = _latex(args, data, types, destination, prefix, cancelled)
    except WorkspaceError:
        raise
    except Exception:
        raise WorkspaceError("试卷生成失败，未发布文件。请检查原题、配图与本地排版组件。") from None
    if not blob or cancelled():
        raise WorkspaceError("未发布导出文件。")
    label = {"student": "学生卷", "teacher": "教师卷", "answers_only": "单独答案", "both": "学生卷和教师卷"}
    title = re.sub(r'[/\\?%*:|"<>]', "_", args.title).strip(". ")[:60] or "试卷"
    name = f"{title}_{label[args.edition]}{ext}"
    with workspace.staging("exports") as stage:
        workspace.write_new(stage / name, blob)
        result = workspace.publish(stage, "exports", {
            "title": args.title, "filename": name, "format": args.format, "count": len(data),
            "sha256": hashlib.sha256(blob).hexdigest(),
        })
    result.update(edition=args.edition, diagnostics=diagnostics, local_path=str(workspace.export_path(result)),
                  seq_nums=[item["question"]["seq_num"] for item in data],
                  missing_answer_seq_nums=[q["question"]["seq_num"] for q in data
                                           if args.edition != "student" and not q["question"]["has_answer"]],
                  download="在「系统设置 → AI 助手接入 → 导出文件」下载。")
    return result

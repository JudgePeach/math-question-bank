"""MathBank desktop tools. Library queries always use an AgentReader snapshot."""

from __future__ import annotations

import base64
from functools import lru_cache
import json
import os
import sqlite3
import stat
import time
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mathbank.agent_reads import AgentReader, AgentReadError
from mathbank.asset_security import (
    MAX_NORMALIZED_IMAGE_BYTES, normalize_raster_image, read_stream_limited, resolve_upload_asset,
)
from mathbank.tiered_storage import readable_path


PAGE_LIMIT = 20
DETAIL_LIMIT = 10
TEXT_LIMIT = 256 * 1024
IMAGE_LIMIT = 4 * 1024 * 1024
INLINE_IMAGE_LIMIT = 8
Number = Annotated[int, Field(ge=1, le=2**63 - 1)]
Short = Annotated[str, Field(max_length=100)]
Page = Annotated[int, Field(ge=1, le=10_000_000)]
Size = Annotated[int, Field(ge=1, le=PAGE_LIMIT)]
Group = Literal["type", "difficulty", "source", "compulsory", "chapter", "knowledge"]
ImageRole = Literal["content", "answer", "review"]


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Location(Arguments):
    version_code: Short | None = Field(None, description="教材版本编码，省略时使用当前版本")
    compulsory: Short = Field("", description="教材册名，精确匹配")
    chapter: Short = Field("", description="章名，精确匹配")
    knowledge: Short = Field("", description="教材小节，区别于考查知识点")


class Catalog(Location):
    query: str = Field("", max_length=200, description="知识点名称、原名、别名或 #编码")
    offset: int = Field(0, ge=0, le=100_000_000)
    limit: Size = 10


class Keyword(Arguments):
    field: Literal["all", "content", "answer_markdown", "review", "source", "tags"] = "all"
    operator: Literal["include", "exclude"] = "include"
    keyword: str = Field(min_length=1, max_length=64)


class QuestionCriteria(Location):
    query: str = Field("", max_length=500, description="字面查询，包含题文、解析、评析、标签、出处和教材")
    search_rules: list[Keyword] | None = Field(None, max_length=8, description="须满足所有包含条件，排除任一命中项")
    source: str = Field("", max_length=500, description="来源包含的文字")
    qtype: Short = Field("", description="题型 value，先查 get_capabilities")
    difficulty: Short = Field("", description="难度 value，先查 get_capabilities")
    knowledge_query: str = Field("", max_length=200, description="考查知识点名称，优先使用已查到的编码")
    knowledge_point_codes: list[Short] | None = Field(None, min_length=1, max_length=64)
    knowledge_point_mode: Literal["any", "all"] = "any"
    knowledge_point_role: Literal["main", "auxiliary", "all"] = "main"
    knowledge_point_status: Literal["all", "confirmed", "suggested"] = "all"
    unlabeled: bool = False
    has_answer: bool | None = None
    has_review: bool | None = None
    has_content_images: bool | None = Field(None, description="按题干是否引用配图筛选，含缺图占位。实际可读性用 get_questions 核对")
    since: str | None = Field(None, max_length=10, description="北京时间入库首日 YYYY-MM-DD，含当天")
    until: str | None = Field(None, max_length=10, description="北京时间入库末日 YYYY-MM-DD，含当天")


class PaperScope(Arguments):
    exclude_ids: list[Number] | None = Field(None, min_length=1, max_length=100, description="排除指定题目，使用库内稳定 ID")
    exclude_paper_ids: list[Number] | None = Field(None, min_length=1, max_length=20,
        description="排除这些已保存试卷中的题目。用 search_papers 查 paper_id")
    used_in_papers: bool | None = Field(None, description="true 仅选已保存试卷用过的题，false 仅选未用过的题，省略不限")


class Filters(QuestionCriteria, PaperScope):
    exclude_related: bool = Field(False, description="同时排除与上述排除项在同一变式组的题")


class Search(Filters):
    page: Page = 1
    page_size: Size = 10
    sort: Literal["asc", "desc"] = "desc"
    compact: bool = Field(False, description="精简候选，保留题号、ID、来源、题干摘要及修订等信息")


class Statistics(Filters):
    group_by: list[Group] | None = Field(None, min_length=1, max_length=2, description="省略时仅统计总题数")
    page: Page = 1
    limit: Size = 10


class Sample(Filters):
    sample_size: Size = Field(description="在全部符合条件的记录中不放回抽取")
    seed: str | None = Field(None, min_length=1, max_length=128)
    compact: bool = Field(False, description="按 search_questions 的精简格式返回候选")


class Details(Arguments):
    ids: list[Number] | None = Field(None, min_length=1, max_length=DETAIL_LIMIT, description="库内稳定 ID")
    seq_nums: list[Number] | None = Field(None, min_length=1, max_length=DETAIL_LIMIT, description="当前网页题号，和 ids 二选一")
    version_code: Short | None = None
    profile: Literal["teaching", "evidence", "student"] = Field("teaching", description="student 只取题干、题干图清单及基本信息")
    image_roles: list[ImageRole] | None = Field(None, min_length=1, max_length=3,
        description="可选，随详情返回指定用途的实际图片。student 仅允许 content，按 images 中的 image_number 对应图片")


class Single(Arguments):
    id: Number | None = Field(None, description="库内稳定 ID，和 seq_num 二选一")
    seq_num: Number | None = Field(None, description="当前网页题号，可能随排序变化")


class Related(Single):
    page: Page = 1
    page_size: Size = 10
    version_code: Short | None = None


class Picture(Single):
    role: ImageRole = Field("content", description="题干、解析或教师评析")
    index: int = Field(1, ge=1, le=100, description="该用途下的第几张图，从 1 开始，包含缺图位置")
    prefer_svg: bool = Field(False, description="客户端支持 SVG 时可开启，未保存矢量图或校验失败时返回位图")


TOOLS = {
    "get_capabilities": (Arguments, "先查询本机题库的题量、教材、题型和难度取值。"),
    "search_knowledge_points": (Catalog, "查找知识点编码、别名和教材位置。用返回的 code 按考点筛题。"),
    "search_questions": (Search, "分页筛题，只返回候选摘要。向用户报告 #seq_num，后续调用用 id。"),
    "get_questions": (Details, "按 ids 或 seq_nums 取题文、解析、评析和配图清单。student 仅取题干，evidence 另含依据。image_roles 可一起看图，最多 8 幅共 4 MiB，未返回的图按用途和序号单取。"),
    "get_question_images": (Picture, "按题目、用途和序号读取一幅配图，默认取第一张题干图。不接受文件路径。"),
    "get_related_questions": (Related, "查同一变式组的其他题，不做相似题推断。"),
    "get_statistics": (Statistics, "统计筛选出的全部题数，可按一到两个字段分组计数。"),
    "sample_questions": (Sample, "在所有命中题中随机抽取候选。相同题库和运行环境下用 seed 复现。"),
}


def tools_for():
    from mathbank.mcp_intake import INTAKE_TOOLS
    from mathbank.mcp_export import EXPORT_TOOLS
    from mathbank.mcp_commit_client import COMMIT_TOOLS
    from mathbank.mcp_papers import PAPER_TOOLS
    from mathbank.mcp_cart import CART_TOOLS
    from mathbank.mcp_corrections import CORRECTION_TOOLS
    return {**TOOLS, **PAPER_TOOLS, **CART_TOOLS, **CORRECTION_TOOLS, **INTAKE_TOOLS, **EXPORT_TOOLS, **COMMIT_TOOLS}


@lru_cache(maxsize=32)
def _input_schema(model):
    """Cache only static schemas. Omit generated English titles, including inside $defs."""
    def compact(value):
        if isinstance(value, dict):
            return {key: compact(item) for key, item in value.items()
                    if not (key == "title" and isinstance(item, str))}
        if isinstance(value, list):
            return [compact(item) for item in value]
        return value

    return compact(model.model_json_schema())


def list_tools():
    return [
        {"name": name, "description": description, "inputSchema": _input_schema(model),
         "annotations": {"readOnlyHint": name not in ("submit_questions", "commit_import", "export_paper", "stage_paper", "propose_corrections"),
                         "destructiveHint": False, "idempotentHint": name != "export_paper",
                         "openWorldHint": False}}
        for name, (model, description) in tools_for().items()
    ]


def _one_id(reader, args):
    if (args.id is None) == (args.seq_num is None):
        raise ValueError("请提供 id 或 seq_num 中的一项")
    if args.id is not None:
        return args.id
    qid = reader.id_at_sequence(args.seq_num)
    if qid is None:
        raise ValueError("没有找到该网页题号，请重新检索")
    return qid


def _role_assets(item, role):
    # A shared image may be the first in the stem but the last in the solution.
    return sorted((a for a in item["assets"] if role in a["roles"]), key=lambda a: a["role_indices"][role])


def _picture(reader, args):
    result = reader.assets(ids=[_one_id(reader, args)], include_seq_num=True, role=args.role)
    if result["missing_ids"]:
        raise ValueError("题目不存在，请重新检索")
    item = result["items"][0]
    choices = _role_assets(item, args.role)
    if args.index > len(choices):
        raise ValueError(f"该用途共有 {len(choices)} 张图片，请检查 role 和 index")
    asset = choices[args.index - 1]
    if asset["status"] != "available":
        raise ValueError(f"该图暂不可读（{asset['status']}），请检查图片和外接资料盘")
    raw, image = _read_image(reader, asset)
    meta = {"id": item["id"], "seq_num": item["seq_num"], "role": args.role, "index": args.index,
            "total": len(choices), "width": image.width, "height": image.height}
    if args.prefer_svg:
        from mathbank.vector_figures import vector_svg
        svg = vector_svg(raw)
        meta["has_vector"] = bool(svg and len(svg) <= IMAGE_LIMIT)
        if meta["has_vector"]:
            return meta, _image_block("image/svg+xml", svg)
    return meta, _image_block(image.media_type, image.data)


def _image_block(media_type, data):
    return {"type": "image", "mimeType": media_type, "data": base64.b64encode(data).decode("ascii")}


def _read_image(reader, asset):
    # Re-resolve from a role-bound database reference, never from MCP input.
    path = resolve_upload_asset(asset["url"], uploads_dir=reader.uploads_dir,
                                url_prefix=reader.uploads_url_prefix, require_file=False)
    path = readable_path(path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_NORMALIZED_IMAGE_BYTES:
            raise ValueError("图片过大或不可读")
        raw = read_stream_limited(handle, MAX_NORMALIZED_IMAGE_BYTES)
    return raw, normalize_raster_image(raw, max_output_bytes=IMAGE_LIMIT)


def _inline_images(reader, result, roles, cancelled):
    """Keep the exact same role indices as get_question_images, even across gaps."""
    blocks, result["images"] = [], []
    remaining, attempts = IMAGE_LIMIT, 0
    for item in result["items"]:
        returned = {}
        for role in roles:
            choices = _role_assets(item, role)
            for index, asset in enumerate(choices, 1):
                meta = dict(id=item["id"], seq_num=item["seq_num"], role=role, index=index, status=asset["status"])
                result["images"].append(meta)
                if asset["status"] != "available":
                    continue
                if asset["url"] in returned:
                    meta["image_number"] = returned[asset["url"]]
                    continue
                if attempts >= INLINE_IMAGE_LIMIT or not remaining:
                    meta["status"] = "deferred"
                    continue
                if cancelled():
                    raise ValueError("已取消读取配图")
                attempts += 1
                try:
                    _, image = _read_image(reader, asset)
                except (ValueError, OSError):
                    meta["status"] = "unreadable"
                    continue
                if len(image.data) > remaining:
                    meta["status"] = "deferred"
                    continue
                remaining -= len(image.data)
                blocks.append(_image_block(image.media_type, image.data))
                meta["image_number"] = returned[asset["url"]] = len(blocks)
    result["images_complete"] = all("image_number" in entry for entry in result["images"])
    return blocks


def _details(reader, args):
    if (args.ids is None) == (args.seq_nums is None):
        raise ValueError("请提供 ids 或 seq_nums 中的一项")
    student = args.profile == "student"
    if student and args.image_roles and args.image_roles != ["content"]:
        raise ValueError("student 只支持题干图 content")
    if args.image_roles and len(set(args.image_roles)) != len(args.image_roles):
        raise ValueError("image_roles 不能重复")
    if student:
        return reader.stems(ids=args.ids, seq_nums=args.seq_nums, version_code=args.version_code)
    result = reader.get_questions(ids=args.ids, seq_nums=args.seq_nums, version_code=args.version_code,
                                  profile=args.profile)
    for item in result["items"]:
        item.pop("tikz_reference_image_path", None)
        for field in ("content_tikz_assets", "answer_tikz_assets"):
            if field in item:
                item[field] = [{k: asset[k] for k in ("image_path", "tikz_code") if k in asset}
                               for asset in item[field] if isinstance(asset, dict)]
    return result


def _query(reader, args):
    values = args.model_dump()
    if isinstance(args, Catalog):
        return reader.knowledge_points(**values)
    if isinstance(args, Details):
        return _details(reader, args)
    if isinstance(args, Related):
        return reader.search(related_to=_one_id(reader, args), page=args.page,
                             page_size=args.page_size, version_code=args.version_code)
    if isinstance(args, Statistics):
        return reader.summarize(**values)
    if isinstance(args, (Sample, Search)):
        compact = values.pop("compact")
        result = reader.search(**values)
        if compact:
            result["items"] = [brief_question(q) for q in result["items"]]
            result["compact"] = True
        return result
    capabilities = reader.capabilities()
    capabilities.update(default_page_size=10, max_page_size=PAGE_LIMIT, max_batch_size=DETAIL_LIMIT,
                        max_image_bytes=IMAGE_LIMIT, max_text_bytes=TEXT_LIMIT, max_inline_images=INLINE_IMAGE_LIMIT,
                        detail_profiles=["teaching", "evidence", "student"], supports_paper_planning=True,
                        saved_papers_available=reader._has("papers", "paper_questions"), supports_paper_drafts=True)
    return capabilities


def brief_question(item):
    source = str(item.get("source") or "")
    return {**{k: item[k] for k in ("id", "seq_num", "question_type", "difficulty", "has_answer", "has_images",
                                    "has_review", "revision_sha256")},
            "source": source[:180], "source_truncated": len(source) > 180,
            "content_preview": item["content_preview"][:160],
            "content_truncated": item["content_truncated"] or len(item["content_preview"]) > 160}


def _error(message):
    return {"isError": True, "content": [{"type": "text", "text": message}]}


def call_tool(name, arguments, *, reader_factory=AgentReader, cancelled=lambda: False):
    """Return MCP content blocks without logging data or leaking driver errors."""
    from mathbank.mcp_papers import PAPER_TOOLS, paper_tool
    from mathbank.mcp_cart import CART_TOOLS, read_cart
    from mathbank.mcp_corrections import CORRECTION_TOOLS, correction_tool
    tools = tools_for()
    if name not in tools:
        return _error("没有此工具，请重新获取工具列表")
    try:
        args = tools[name][0].model_validate(arguments)
        image = None
        if name == "export_paper":
            from mathbank.mcp_export import export_paper
            data = export_paper(args, reader_factory, cancelled)
        elif name in ("preview_import", "commit_import"):
            from mathbank.mcp_commit_client import send_import
            data = send_import(args, cancelled)
        elif name not in TOOLS and name not in PAPER_TOOLS and name not in CART_TOOLS and name not in CORRECTION_TOOLS:
            from mathbank.mcp_intake import intake
            data, image = intake(args, reader_factory, cancelled)
        else:
            with reader_factory(include_reference_images=False, include_role_indices=True) as reader:
                deadline = time.monotonic() + 45
                reader.connection.set_progress_handler(lambda: cancelled() or time.monotonic() > deadline, 10000)
                if isinstance(args, Picture):
                    data, image = _picture(reader, args)
                elif name in CART_TOOLS:
                    data = read_cart(reader, args)
                elif name in CORRECTION_TOOLS:
                    data = correction_tool(reader, args, cancelled)
                elif name in PAPER_TOOLS:
                    data = paper_tool(reader, args, cancelled)
                else:
                    data = _query(reader, args)
                    if isinstance(args, Details) and args.image_roles:
                        image = _inline_images(reader, data, args.image_roles, cancelled)
                    if name == "get_capabilities":
                        from mathbank import mcp_workspace as workspace
                        data.update(read_only=False, query_read_only=True, supports_question_creation=True,
                                    supports_export=True, supports_cart_review=True, supports_correction_proposals=True,
                                    correction_approval="仅教师在本机网页逐题勾选后可应用或撤回。",
                                    max_submission_size=workspace.MAX_SUBMISSION,
                                    max_pdf_submission_size=workspace.MAX_PDF_SUBMISSION,
                                    max_pdf_pages_per_read=workspace.MAX_PDF_PAGES_PER_READ, max_export_size=100,
                                    model_usage="识图、拆题、解题与分类由当前助手完成，题库 MCP 不调用模型 API。")
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(text.encode("utf-8")) > TEXT_LIMIT:
            return _error("结果过长，请缩小筛选范围、减少每页数量或分批读取详情")
        content = [{"type": "text", "text": text}]
        if isinstance(image, list):
            content.extend(image)
        elif image:
            content.append(image)
        return {"structuredContent": data, "content": content, "isError": False}
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_url=False)
        fields = {str(e["loc"][0]) for e in errors if e["loc"] and e["loc"][0] in tools[name][0].model_fields}
        return _error("请按工具说明检查参数" + ("（" + "、".join(sorted(fields)) + "）" if fields else ""))
    except FileNotFoundError:
        return _error("未找到题库或配图，请检查题库目录并先启动一次题库")
    except (OSError, sqlite3.Error, UnicodeError, OverflowError, RecursionError):
        return _error("题库或配图暂不可读，请检查资料盘或缩小查询范围后重试")
    except (ValueError, AgentReadError) as exc:
        return _error(str(exc))

"""Small, fixed mobile operations over the current desktop application's domain routes.

The mobile process never receives a desktop token, user-selected filesystem path,
arbitrary request target, OCR provider settings, or raw model/audit metadata.
"""
from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import io
import json
import re
from pathlib import Path

import httpx2
from PIL import Image, ImageOps

from mathbank.asset_security import resolve_upload_asset, normalize_raster_image
from mathbank.curriculums import DEFAULT_DIFFICULTIES, DEFAULT_QUESTION_TYPES
from mathbank.question_assets import embedded_question_assets, image_reference_spans, rewrite_question_asset_paths
from mathbank.question_search import MAX_SEARCH_RULES, MAX_SEARCH_RULE_KEYWORD, normalize_question_search_rules
from mathbank.tiered_storage import readable_path

LEVELS = {"sample": 0, "read": 1, "paper": 2, "edit": 3, "ocr": 4}
ACTIONS = {
    "config": 1, "search": 1, "detail": 1, "image": 1, "points": 1,
    "papers": 1, "paper": 1, "basket": 2, "draft": 2, "draftSave": 2,
    "paperSave": 2, "export": 2, "upload": 3, "write": 3, "ocr": 4,
}
TEXT_FIELDS = ("content", "answer_markdown", "review")
FILTERS = ("q", "qtype", "difficulty", "source", "compulsory", "chapter", "knowledge")
MOBILE_IMAGE = re.compile(r"mb-image-([0-9]+|[a-f0-9]{32})")
LIMIT = 4 * 1024 * 1024
# Bound extra text on a mobile connection. Large questions still open via detail.
PAGE_DETAIL_BYTES = 256 * 1024
ITEM_DETAIL_BYTES = 64 * 1024
INLINE_PICTURE_BYTES = 192 * 1024


class Refused(Exception):
    def __init__(self, code: str, **safe):
        super().__init__(code)
        self.response = {"error": code, **safe}


def integer(value, lo=1, hi=2**31-1):
    if type(value) is not int or not lo <= value <= hi:
        raise Refused("invalid")
    return value


def text(value, size=200):
    if not isinstance(value, str) or len(value) > size or "\x00" in value:
        raise Refused("invalid")
    return value


def key(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{32}", value):
        raise Refused("invalid")
    return value


def image_data(value):
    try:
        raw = base64.b64decode(text(value, 2_900_000), validate=True)
        if not raw or len(raw) > 2 << 20:
            raise ValueError()
        return normalize_raster_image(raw, max_pixels=4_000_000)
    except (TypeError, ValueError, OSError):
        raise Refused("image") from None


def _options(items):
    return [{"value": item["value"], "label": item.get("label") or item["value"]}
            for item in items or [] if isinstance(item, dict)
            and isinstance(item.get("value"), str) and item["value"].strip()]


def _visible(q):
    fields = [str(q.get(field) or "") for field in TEXT_FIELDS]
    paths = list(q.get("image_paths") or []) + embedded_question_assets(*fields)
    for asset in (*q.get("content_tikz_assets", []), *q.get("answer_tikz_assets", [])):
        if isinstance(asset, dict) and asset.get("image_path"):
            paths.append(asset["image_path"])
    return list(dict.fromkeys(str(p) for p in paths if p))


def question(q, *, full=False):
    paths = _visible(q)
    mapping = {path: f"mb-image-{i}" for i, path in enumerate(paths)}
    stem = rewrite_question_asset_paths(str(q.get("content") or ""), mapping)
    result = {k: q.get(k) for k in (
        "id", "seq_num", "version_code", "question_type", "difficulty", "has_answer",
        "category_compulsory", "category_chapter", "category_knowledge",
    )}
    result.update(
        source=str(q.get("source") or "")[:500], content=stem if full else stem[:850],
        truncated=not full and len(stem) > 850,
        knowledge_points=[{k: item.get(k) for k in ("code", "name", "role", "status")}
                          for item in q.get("knowledge_points") or []],
        image_count=len(paths),
    )
    if full:
        for field in ("answer_markdown", "review"):
            result[field] = rewrite_question_asset_paths(str(q.get(field) or ""), mapping)
        result["edit_revision"] = q.get("edit_revision")
        result["source"] = q.get("source") or ""
        result["tags"] = q.get("tags") or ""
        result["images"] = list(mapping.values())
        result["references"] = [{k: item.get(k) for k in ("source_question_id", "seq_num", "field")}
                                for item in q.get("question_references", []) if isinstance(item, dict)]
    return result


def _page_items(rows, expand):
    remaining = PAGE_DETAIL_BYTES
    items = []
    for row in rows:
        if expand and row.get("edit_revision") and remaining:
            detail = question(row, full=True)
            size = len(json.dumps(detail, ensure_ascii=False, separators=(",", ":")).encode())
            if size <= min(remaining, ITEM_DETAIL_BYTES):
                items.append(detail)
                remaining -= size
                continue
        items.append(question(row))
    return items


def _thumbnail(path, uploads_dir, prefix):
    try:
        candidate = resolve_upload_asset(path, uploads_dir=uploads_dir, url_prefix=prefix, require_file=False)
        with Image.open(readable_path(candidate)) as im:
            if im.width * im.height > 30_000_000:
                raise ValueError()
            frame = ImageOps.exif_transpose(im)
            frame.thumbnail((1650, 1650), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            rgb = frame.convert("RGBA")
            canvas = Image.new("RGB", rgb.size, "white")
            canvas.paste(rgb, mask=rgb.getchannel("A"))
            canvas.save(out, "JPEG", quality=91)
        return {"image": base64.b64encode(out.getvalue()).decode("ascii")}
    except Exception:
        raise Refused("asset") from None


def paper_input(value):
    if not isinstance(value, dict):
        raise Refused("invalid")
    title = text(value.get("title", "")).strip()
    style = value.get("paper_type", "quiz")
    parts = value.get("questions")
    if not title or style not in ("exam", "quiz", "exam_19") or not isinstance(parts, list) or not 1 <= len(parts) <= 200:
        raise Refused("invalid")
    items = []
    for entry in parts:
        if not isinstance(entry, dict):
            raise Refused("invalid")
        items.append({"id": integer(entry.get("id")), "score": integer(entry.get("score"), 0, 100)})
    if len({item["id"] for item in items}) != len(items):
        raise Refused("invalid")
    return {"title": title, "subtitle": text(value.get("subtitle", "")), "paper_type": style,
            "questions": items, "show_notice": style != "quiz", "show_secret": style != "quiz"}


class Desktop:
    def __init__(self, app, *, local_token, settings, uploads_dir, upload_prefix):
        self.app = app
        self.token = local_token
        self.settings = settings
        self.uploads = Path(uploads_dir)
        self.prefix = upload_prefix

    async def call(self, path, *, method="GET", binary=False, full_page=False, **kwargs):
        # Only server-selected route constants and validated integer IDs reach this transport.
        async def dispatch(scope, receive, send):
            if full_page and scope["path"] == "/api/questions":
                scope["mathbank.full_page"] = True
            await self.app(scope, receive, send)

        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=dispatch, raise_app_exceptions=False),
            base_url="http://127.0.0.1", trust_env=False, follow_redirects=False, timeout=None,
        ) as client:
            res = await client.request(method, path, headers={"X-Local-Token": self.token}, **kwargs)
        if res.status_code == 404:
            raise Refused("missing")
        if res.status_code == 409:
            raise Refused("stale")
        if res.status_code == 429:
            raise Refused("busy")
        if res.status_code != 200:
            if path == "/api/ocr":
                raise Refused("recognition")
            if binary:
                raise Refused("exportFailed")
            if res.status_code >= 500:
                raise Refused("unknown" if method in {"PUT", "POST"} else "unavailable")
            raise Refused("invalid")
        if binary:
            return res.content
        return res.json()

    def config(self):
        with self.settings.write_lock:
            meta = self.settings.get_metadata()
            return {
                "types": _options(meta.get("question_types")) or _options(DEFAULT_QUESTION_TYPES),
                "difficulty": _options(meta.get("difficulties")) or _options(DEFAULT_DIFFICULTIES),
                "version": self.settings.get_active_version_code(),
                "curriculum": copy.deepcopy(self.settings.get_current_curriculum()),
                "keyword_rules": {"limit": MAX_SEARCH_RULES, "length": MAX_SEARCH_RULE_KEYWORD},
            }

    async def detail(self, value):
        qid = integer(value.get("id") or value.get("sequence"))
        if value.get("id"):
            return await self.call(f"/api/questions/{qid}")
        return await self.call("/api/questions/by-sequence", params={"seq_num": qid})

    async def _mobile_detail(self, data):
        raw = await self.detail(data)
        result = question(raw, full=True)
        if data.get("picture") is not True or not result["images"]:
            return result
        # A number lookup or paper tap has no prefetched page. Resolve the
        # first visible figure from exactly the same revision, never from a
        # phone-supplied asset path. Extra/large figures use the normal reader.
        if len(json.dumps(result, ensure_ascii=False).encode()) > PAGE_DETAIL_BYTES:
            return result
        for ref, path in zip(result["images"], _visible(raw)):
            token = re.compile(re.escape(ref) + r"(?![0-9a-f])")
            if not token.search(result["content"]) and any(
                token.search(result[field]) for field in ("answer_markdown", "review")
            ):
                continue
            try:
                preview = await asyncio.to_thread(_thumbnail, path, self.uploads, self.prefix)
            except Refused:
                break
            if len(preview["image"]) <= INLINE_PICTURE_BYTES:
                result["picture"] = {"ref": ref, **preview}
            break
        return result

    async def basket(self, ids):
        if not isinstance(ids, list) or not 1 <= len(ids) <= 200:
            raise Refused("invalid")
        keys = [integer(i) for i in ids]
        if len(keys) != len(set(keys)):
            raise Refused("invalid")
        data = await self.call("/api/paper/questions", params={"ids": ",".join(map(str, keys))})
        rows = [question(q) for q in data["data"]]
        if {r["id"] for r in rows} != set(keys):
            raise Refused("missing")
        return {"items": rows}

    async def read(self, action, data, local):
        if action == "config":
            return await asyncio.to_thread(self.config)
        if action == "search":
            params = {k: text(data.get(k, ""), 350) for k in FILTERS if data.get(k)}
            if "rules" in data:
                rules = data["rules"]
                try:
                    normalize_question_search_rules(rules)
                except ValueError:
                    raise Refused("invalid") from None
                # Construct repeated parameters for the desktop query. The phone
                # cannot supply an arbitrary query string or override pagination.
                params["search_rule"] = [
                    json.dumps({**rule, "keyword": rule["keyword"].strip()}, ensure_ascii=False)
                    for rule in rules
                ]
            params["page"] = integer(data.get("page", 1), 1, 2_000_000)
            params["page_size"] = 12
            if data.get("point"):
                params.update(knowledge_point_codes=text(data["point"], 100), knowledge_point_role="all")
            expand = data.get("expand") is True
            results = await self.call("/api/questions", params=params, full_page=expand)
            page = {k: results[k] for k in ("page", "total", "total_pages")}
            page["items"] = _page_items(results["items"], expand)
            if data.get("home") is True:
                page["config"] = await asyncio.to_thread(self.config)
            return page
        if action == "points":
            data = await self.call("/api/knowledge-points", params={"q": text(data.get("q", "")), "limit": 40})
            return {"items": [{"name": p["name"], "code": p["code"]} for p in data["items"]]}
        if action == "detail":
            return await self._mobile_detail(data)
        if action == "image":
            ref = text(data.get("ref"), 48)
            if not MOBILE_IMAGE.fullmatch(ref):
                raise Refused("invalid")
            index = ref[9:]
            if len(index) == 32:
                path = local.asset(key(index))
            else:
                q = await self.detail(data)
                if data.get("revision") != q.get("edit_revision"):
                    raise Refused("stale")
                paths = _visible(q)
                path = paths[integer(int(index), 0, len(paths)-1)]
            result = await asyncio.to_thread(_thumbnail, path, self.uploads, self.prefix)
            if data.get("preload") is True and len(result["image"]) > INLINE_PICTURE_BYTES:
                return {"deferred": True}
            return result
        if action == "basket":
            return await self.basket(data.get("ids"))
        if action == "papers":
            papers = (await self.call("/api/papers"))["data"]
            page = integer(data.get("page", 1))
            return {"total": len(papers), "items": [
                {k: row.get(k) for k in ("id", "title", "subtitle", "paper_type", "total_score",
                                         "question_count", "created_at")}
                for row in papers[(page-1)*15:page*15]]}
        if action == "paper":
            pid = integer(data.get("id"))
            raw = (await self.call(f"/api/papers/{pid}"))["data"]
            rows = raw.get("questions", [])
            return {"title": raw["title"], "subtitle": raw.get("subtitle") or "", "paper_type": raw["paper_type"],
                    "questions": [{"id": i["id"], "score": i["score"]} for i in rows],
                    "has_overrides": any(set(i) - {"question", "id", "score"} for i in rows)}
        raise Refused("invalid")

    async def upload(self, data, local, ocr):
        image = await asyncio.to_thread(image_data, data.get("image"))
        path = "/api/ocr" if ocr else "/api/upload"
        raw = await self.call(path, method="POST", files={"file": ("photo"+image.extension, image.data, "application/octet-stream")},
                              data={"skip_tikz": "true"} if ocr else {})
        if not ocr:
            ref = local.remember_asset(raw["file_path"])
            return {"ref": ref}
        markdown = raw.get("latex") or ""
        paths = embedded_question_assets(markdown)
        mapping = {p: local.remember_asset(p) for p in paths}
        return {"content": rewrite_question_asset_paths(markdown, mapping), "images": list(mapping.values())}

    async def write(self, data, local):
        cfg = await asyncio.to_thread(self.config)
        if data.get("version_code") != cfg["version"]:
            raise Refused("stale")
        original = await self.detail(data) if data.get("id") else {}
        if original and data.get("revision") != original["edit_revision"]:
            raise Refused("stale")
        form = {k: text(data.get(k, ""), limit) for k, limit in (
            ("content", 200000), ("answer_markdown", 500000), ("review", 200000),
            ("source", 500), ("tags", 500), ("question_type", 50), ("difficulty", 50),
            ("category_compulsory", 100), ("category_chapter", 100), ("category_knowledge", 100),
        )}
        if not form["content"].strip():
            raise Refused("invalid")
        for field, opts in (("difficulty", "difficulty"), ("question_type", "types")):
            if form[field] not in {x["value"] for x in cfg[opts]} and form[field] != original.get(field):
                raise Refused("invalid")
        refs = _visible(original)
        available = {f"mb-image-{i}": path for i, path in enumerate(refs)}
        # Preserve all original attachments; the phone can append only its own uploads.
        photos = data.get("images", [])
        if not isinstance(photos, list) or len(photos) > 64:
            raise Refused("invalid")
        for short in photos:
            if not isinstance(short, str) or not MOBILE_IMAGE.fullmatch(short):
                raise Refused("invalid")
            if short not in available:
                available[short] = local.asset(key(short[9:]))
        for field in TEXT_FIELDS:
            value = form[field]
            if embedded_question_assets(value) or re.search(r"(?i)static[\\/]+(?:test_)?uploads[\\/]", value):
                raise Refused("asset")
            for start, end, ref in reversed(list(image_reference_spans(value, local_only=False))):
                if ref not in available:
                    raise Refused("asset")
                value = value[:start]+available[ref]+value[end:]
            form[field] = value
        form["image_paths"] = json.dumps(list(dict.fromkeys(available.values())))
        for name in ("tikz_code", "tikz_reference_image_path", "figure_align", "figure_size"):
            if original.get(name):
                form[name] = original[name]
        if original.get("content_tikz_assets"):
            form["content_tikz_assets"] = json.dumps(original["content_tikz_assets"])
        form["answer_tikz_assets"] = json.dumps(original.get("answer_tikz_assets", []))
        form["image_layouts"] = json.dumps(original.get("image_layouts", {}))
        form["expected_version_code"] = cfg["version"]
        if original:
            form["expected_edit_revision"] = original["edit_revision"]
        if "points" in data:
            points = data["points"]
            if not isinstance(points, list) or len(points) > 64:
                raise Refused("invalid")
            known = {x["code"]: x for x in original.get("knowledge_points", [])}
            selected = []
            for p in points:
                if not isinstance(p, dict) or p.get("role") not in ("main", "auxiliary"):
                    raise Refused("invalid")
                code = text(p.get("code"), 100)
                selected.append({**known.get(code, {}), "code": code, "role": p["role"], "status": known.get(code, {}).get("status","confirmed")})
            form["knowledge_points"] = json.dumps(selected, ensure_ascii=False)
        checked = await self.call("/api/questions/check-duplicates", method="POST",
                                  json={"items": [{**form, "exclude_id": original.get("id")}]})
        item = checked["items"][0]
        candidates = item["candidates"]
        form["duplicate_snapshot_hash"] = item["snapshot_hash"]
        if candidates:
            stamp = hashlib.sha256(json.dumps([item["snapshot_hash"],
                [(c["id"], c["snapshot_hash"]) for c in candidates]]).encode()).hexdigest()
            if data.get("confirmed") != stamp:
                raise Refused("duplicate", stamp=stamp, candidates=[
                    {"id": c["id"], "seq_num": c["seq_num"], "level": c["level"],
                     "content": re.sub(r"/?static/(?:test_)?uploads/[^\s)]+", "配图", c["content"])}
                    for c in candidates])
            form["duplicate_override"] = "independent"
        route = "/api/questions" + (f"/{original['id']}" if original else "")
        saved = await self.call(route, method="PUT" if original else "POST", data=form)
        result = saved.get("question") or {}
        return {"id": result.get("id"), "sequence": result.get("seq_num"), "revision": result.get("edit_revision"),
                "warning": bool(saved.get("warning") or not checked.get("index", {}).get("ready", True))}

    async def paper(self, action, data):
        prepared = paper_input(data)
        if action == "paperSave":
            result = await self.call("/api/paper/save", method="POST", json=prepared)
            return {"id": result["paper_id"]}
        fmt = data.get("format")
        if fmt not in ("pdf","word"):
            raise Refused("invalid")
        prepared.update(as_single_docx=True, include_answers=data.get("answers") is True)
        content = await self.call("/api/paper/export/"+fmt, method="POST", json=prepared, binary=True)
        if len(content) > 24 << 20 or not content.startswith(b"%PDF" if fmt=="pdf" else b"PK"):
            raise Refused("exportFailed")
        return content

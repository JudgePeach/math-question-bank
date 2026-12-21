"""Read-only, bounded question access shared by the Agent CLI and HTTP API.

This module deliberately does not import ``database`` or application startup.
Each reader owns one real SQLite read transaction; it never initializes a
schema, seeds catalogues, restores retained assets, or changes stored content.
"""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from mathbank.agent_selection import Selection, add_content_filters, add_paper_filters, grouped_counts, sample_ids
from mathbank.curriculums import (
    CURRICULUM_NAMES, DEFAULT_DIFFICULTIES, DEFAULT_QUESTION_TYPES,
    normalize_version_code,
)
from mathbank.paths import DATABASE_FILE, DATA_BACKUP_DIR, PROJECT_ROOT, UPLOADS_DIR
from mathbank.question_assets import embedded_question_assets
from mathbank.question_ranks import MAX_RANK_TARGETS, ranks_for_targets
from mathbank.question_search import (
    IMAGE_MARKERS, IMAGE_SEARCH_FIELDS, SQLITE_SEARCH_FUNCTION, normalize_question_search_rules,
    register_question_search_function, use_byte_prefilter,
)
from mathbank.source_comments import strip_source_attribution_comment
from mathbank.sub_knowledge import detect_curriculum_version


PROFILES = ("candidate", "teaching", "evidence")
MAX_BATCH_SIZE = 100
_AUDIT_FIELDS = ("scope", "evidence_source", "evidence", "reason", "origin")


class AgentReadError(RuntimeError):
    """A safe diagnostic which contains no local database or credential path."""


def _json(value, default):
    if value is None or value == "":
        return default
    if value == "[]":
        return []
    try:
        return json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return default


def _text(value, name, maximum=500):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > maximum or "\x00" in value:
        raise ValueError(f"{name} 必须是不超过 {maximum} 字符的文本")
    return value.strip()


def _integer(value, name, minimum=1, maximum=2**63 - 1):
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{name} 必须在 {minimum} 至 {maximum} 之间")
    return value


def _ids(values, label="题目 ID"):
    if not isinstance(values, (list, tuple)) or not values or len(values) > MAX_BATCH_SIZE:
        raise ValueError(f"{label} 必须是 1 至 {MAX_BATCH_SIZE} 项的数组")
    result = []
    for value in values:
        value = _integer(value, label)
        if value in result:
            raise ValueError(f"{label} 不能重复")
        result.append(value)
    return result


def _like(value):
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _field_match(field, keyword, params, *, mask_images=False):
    """Only fields from the fixed search lists reach this SQL builder."""
    column = f"q.{field}"
    pattern = _like(keyword)
    match = f"{column} LIKE ? ESCAPE '\\'"
    if field in IMAGE_SEARCH_FIELDS and use_byte_prefilter(keyword):
        match = f"(instr(CAST({column} AS BLOB), CAST(? AS BLOB)) > 0 AND {match})"
        params.append(keyword)
    params.append(pattern)
    if mask_images and field in IMAGE_SEARCH_FIELDS:
        possible_image = " OR ".join(
            f"instr(CAST({column} AS BLOB), CAST(? AS BLOB)) > 0" for _ in IMAGE_MARKERS)
        params.extend(IMAGE_MARKERS)
        projected = f"{SQLITE_SEARCH_FUNCTION}({column}, ?) LIKE ? ESCAPE '\\'"
        match = f"CASE WHEN {match} THEN CASE WHEN {possible_image} THEN {projected} ELSE 1 END ELSE 0 END"
        params.extend((keyword, pattern))
    return match


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _revision(row):
    return _hash(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


class AgentReader:
    """Use as a context manager. Paths are injected by trusted local callers."""

    def __init__(self, db_path=DATABASE_FILE, *, uploads_dir=UPLOADS_DIR,
                 metadata_path=None, active_version_code=None, include_local_paths=False,
                 include_reference_images=True, include_role_indices=False):
        self.db_path = Path(db_path).resolve()
        self.uploads_dir = Path(uploads_dir).resolve()
        self.uploads_url_prefix = "static/test_uploads" if self.uploads_dir.name == "test_uploads" else "static/uploads"
        self.metadata_path = Path(metadata_path) if metadata_path is not None else (
            DATA_BACKUP_DIR / "custom_metadata.json" if self.db_path == DATABASE_FILE.resolve()
            else self.db_path.parent / "data_backup" / "custom_metadata.json"
        )
        self._active_version = active_version_code
        self.include_local_paths = bool(include_local_paths)
        self.include_reference_images = include_reference_images
        self.include_role_indices = include_role_indices
        self.connection = None
        self._sequences = None
        self._code_aliases = None

    def __enter__(self):
        if self.connection is not None:
            raise AgentReadError("读取会话已经打开")
        if not self.db_path.is_file():
            raise FileNotFoundError("题库数据库不存在；只读查询不会创建数据库")
        try:
            # Path.as_uri imports the HTTP client on recent Python. POSIX
            # SQLite URIs only need the absolute filesystem bytes escaped.
            if os.name == "posix":
                from urllib.parse import quote_from_bytes
                uri = "file://" + quote_from_bytes(bytes(self.db_path))
            else:
                uri = self.db_path.as_uri()
            self.connection = sqlite3.connect(
                uri + "?mode=ro", uri=True, timeout=5, isolation_level=None,
            )
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA query_only=ON")
            self.connection.execute("BEGIN")
            self._sequences = {}
            self._custom_order = None
            self._mixed_order = False
            self.tables = {row[0] for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            if "questions" not in self.tables:
                raise AgentReadError("当前文件不是可读取的题库：缺少 questions 表")
            self.columns = {row[1] for row in self.connection.execute("PRAGMA table_info(questions)")}
            if not {"id", "content"}.issubset(self.columns):
                raise AgentReadError("题库结构不兼容；只读查询不会迁移数据库")
            try:
                self.metadata = json.loads(self.metadata_path.read_text(encoding="utf-8"))
                if not isinstance(self.metadata, dict):
                    self.metadata = {}
            except (OSError, ValueError):
                self.metadata = {}
            self.active_version_code = normalize_version_code(
                self._active_version or detect_curriculum_version(self.metadata)
            )
            return self
        except Exception:
            self.close()
            raise

    def __exit__(self, exc_type, exc, traceback):
        self.close()

    def close(self):
        if self.connection is not None:
            try:
                self.connection.rollback()
            finally:
                self.connection.close()
                self.connection = None

    def _execute(self, statement, params=()):
        if self.connection is None:
            raise AgentReadError("请在 with AgentReader(...) 读取会话中执行查询")
        return self.connection.execute(statement, params)

    def _version(self, version_code):
        return normalize_version_code(version_code or self.active_version_code)

    def _uses_display_order(self):
        if self._custom_order is None:
            self._custom_order = "display_order" in self.columns and bool(self._execute(
                "SELECT 1 FROM questions WHERE display_order IS NOT NULL LIMIT 1"
            ).fetchone())
            self._mixed_order = self._custom_order and bool(self._execute(
                "SELECT 1 FROM questions WHERE display_order IS NULL LIMIT 1"
            ).fetchone())
        return self._custom_order

    def _ordered_ids(self, sort, *, sequence=False):
        """An unfiltered ID cursor. SQLite merges two index ranges for mixed order."""
        direction = "DESC" if sort.endswith("desc") else "ASC"
        if not sort.startswith("id_") and self._uses_display_order():
            if self._mixed_order:
                return (
                    "SELECT id,display_order AS sort_key FROM questions WHERE display_order IS NOT NULL "
                    "UNION ALL SELECT id,id AS sort_key FROM questions WHERE display_order IS NULL "
                    f"ORDER BY sort_key {direction},id {direction}"
                )
            key = "display_order"
        elif not sequence and not sort.startswith("id_") and "created_at" in self.columns:
            key = "created_at"
        else:
            return f"SELECT q.id FROM questions q ORDER BY q.id {direction}"
        return f"SELECT q.id FROM questions q ORDER BY q.{key} {direction},q.id {direction}"

    def _id_window(self, sort, total, offset, limit, *, sequence=False):
        """Read the nearer end of the order index, reversing just this slice."""
        if offset >= total:
            return []
        limit = total - offset if limit == -1 else min(limit, total - offset)
        tail = total - offset - limit
        reverse = tail < offset
        if reverse:
            prefix = "id_" if sort.startswith("id_") else ""
            sort = prefix + ("asc" if sort.endswith("desc") else "desc")
        sql = self._ordered_ids(sort, sequence=sequence)
        cursor = self._execute(sql + " LIMIT ? OFFSET ?", (limit, tail if reverse else offset))
        ids = [row[0] for row in cursor]
        if reverse:
            ids.reverse()
        return ids

    def _number_all(self):
        cursor = self._execute(self._ordered_ids("asc", sequence=True))
        self._sequences = {row[0]: n for n, row in enumerate(cursor, 1)}

    def _number(self, ids):
        missing = {qid for qid in ids if qid not in self._sequences}
        if missing:
            if len(missing) > MAX_RANK_TARGETS or sqlite3.sqlite_version_info < (3, 25):
                self._number_all()
            else:
                self._sequences.update(ranks_for_targets(
                    self._execute, missing, has_display_order="display_order" in self.columns,
                ))
        return self._sequences

    def _ids_at_numbers(self, requested):
        total = self._execute("SELECT count(*) FROM questions").fetchone()[0]
        numbers = sorted(n for n in requested if n <= total)
        if not numbers:
            return {}
        # Contiguous batches need a single seek. Walk a scattered batch
        # once instead of scanning the same index ranges for every number.
        wanted = set(numbers)
        groups = []
        for number in numbers:
            if not groups or number - groups[-1][0] >= MAX_BATCH_SIZE:
                groups.append([number])
            else:
                groups[-1].append(number)
        # A handful of sparse requests near either end need only short seeks.
        # Bound cumulative index work for scattered middle-of-library requests.
        walk = sum(min(g[0] - 1, total - g[-1]) + len(g) for g in groups)
        if len(groups) > 4 and walk > 2 * total:
            self._number_all()
            return {n: qid for qid, n in self._sequences.items() if n in wanted}
        found = {}
        for group in groups:
            first, last = group[0], group[-1]
            ids = self._id_window("asc", total, first - 1, last - first + 1, sequence=True)
            for number, qid in enumerate(ids, first):
                self._sequences[qid] = number
                if number in wanted:
                    found[number] = qid
        return found

    def _has(self, *tables):
        return all(table in self.tables for table in tables)

    def _enum(self, field, metadata_key, defaults):
        labels = {item["value"]: item.get("label", item["value"]) for item in defaults}
        configured = self.metadata.get(metadata_key, [])
        if isinstance(configured, list):
            labels.update({item["value"]: item.get("label", item["value"])
                           for item in configured if isinstance(item, dict)
                           and isinstance(item.get("value"), str)
                           and isinstance(item.get("label", item["value"]), str)})
        counts = {row[0]: row[1] for row in self._execute(
            f"SELECT {field},COUNT(*) FROM questions GROUP BY {field}"
        )} if field in self.columns else {}
        return [{"value": value, "label": labels.get(value, value), "count": counts.get(value, 0)}
                for value in dict.fromkeys([*labels, *counts]) if value is not None]

    def capabilities(self):
        return {
            "read_only": True, "schema_version": self._execute("PRAGMA user_version").fetchone()[0],
            "total_questions": self._execute("SELECT COUNT(*) FROM questions").fetchone()[0],
            "active_version_code": self.active_version_code,
            "curriculum_versions": [{"value": code, "label": name} for code, name in CURRICULUM_NAMES.items()],
            "question_types": self._enum("question_type", "question_types", DEFAULT_QUESTION_TYPES),
            "difficulties": self._enum("difficulty", "difficulties", DEFAULT_DIFFICULTIES),
            "profiles": list(PROFILES), "default_page_size": 20, "max_page_size": 100,
            "max_batch_size": MAX_BATCH_SIZE,
            "knowledge_points_available": self._has("knowledge_points", "question_knowledge_points"),
            "curriculum_mappings_available": self._has("question_curriculums"),
            "query_is_literal": True,
            "identity_note": "向用户报告网页题号时使用 seq_num。题号可随增删或排序变化，id 用于库内稳定引用。",
            "quality_note": "has_answer 仅表示有答案；知识点标注状态不证明题文或答案已核验",
            "content_sources_note": "逐题 source 保留具体出处；公共资料来源声明见 mathbank/resources/content_sources.json",
        }

    def _point_codes(self, codes):
        if codes is None:
            return []
        if isinstance(codes, str) or not isinstance(codes, (list, tuple)) or len(codes) > 64:
            raise ValueError("知识点编码必须是不超过64项的数组")
        normalized = []
        for value in codes:
            if not isinstance(value, str) or not value.strip():
                raise ValueError("知识点编码必须是非空文本")
            normalized.append(self._canonical_point_code(_text(value, "知识点编码", 100)))
        return list(dict.fromkeys(normalized))

    def _canonical_point_code(self, code):
        """Reuse the catalogue's shipped identity aliases without seeding it."""
        if self._code_aliases is None:
            path = PROJECT_ROOT / "mathbank" / "resources" / "knowledge_points.json"
            try:
                resource = json.loads(path.read_text(encoding="utf-8"))
                aliases = resource.get("source_code_aliases", {})
                self._code_aliases = aliases if isinstance(aliases, dict) else {}
            except (OSError, ValueError, AttributeError):
                self._code_aliases = {}
        return self._code_aliases.get(code, code)

    def _knowledge_sql(self, query, version_code, compulsory, chapter, knowledge):
        if not self._has("knowledge_points"):
            raise AgentReadError("当前题库没有独立知识点目录；请使用正文或教材分类检索")
        clauses, params = [], []
        if query:
            if query.startswith("#"):
                clauses.append("k.code=?")
                params.append(self._canonical_point_code(query[1:].strip()))
            else:
                clauses.append("(" + " OR ".join(f"k.{field} LIKE ? ESCAPE '\\'"
                               for field in ("code", "name", "original_name", "aliases")) + ")")
                params.extend([_like(query)] * 4)
        paths = {"compulsory": compulsory, "chapter": chapter, "knowledge": knowledge}
        paths = {key: _text(value, key, 100) for key, value in paths.items() if value}
        if paths:
            if not self._has("knowledge_point_curriculums"):
                raise AgentReadError("当前题库没有知识点教材关联")
            path_sql = " AND ".join(f"p.{key}=?" for key in paths)
            clauses.append("EXISTS(SELECT 1 FROM knowledge_point_curriculums p WHERE "
                           "p.point_code=k.code AND p.version_code=? AND " + path_sql + ")")
            params.extend([version_code, *paths.values()])
        return " AND ".join(clauses) or "1=1", params

    def knowledge_points(self, query="", version_code=None, compulsory="", chapter="", knowledge="",
                         limit=20, offset=0):
        query = _text(query, "知识点搜索", 200)
        limit = _integer(limit, "目录返回条数", 1, 100)
        offset = _integer(offset, "目录偏移", 0)
        version = self._version(version_code)
        where, params = self._knowledge_sql(query, version, compulsory, chapter, knowledge)
        total = self._execute("SELECT COUNT(*) FROM knowledge_points k WHERE " + where, params).fetchone()[0]
        rows = self._execute("SELECT k.* FROM knowledge_points k WHERE " + where +
                             " ORDER BY k.name,k.code LIMIT ? OFFSET ?", [*params, limit, offset]).fetchall()
        paths = self._point_paths([row["code"] for row in rows])
        items = []
        for row in rows:
            item = dict(row)
            item["aliases"] = _json(item.get("aliases"), [])
            item["curriculum_paths"] = paths[item["code"]]
            items.append(item)
        return {"items": items, "total": total, "limit": limit, "offset": offset,
                "next_offset": offset + limit if offset + limit < total else None,
                "truncated": offset + len(items) < total, "version_code": version}

    def _point_paths(self, codes):
        paths = defaultdict(list)
        if not codes or not self._has("knowledge_point_curriculums"):
            return paths
        fields = "version_code,compulsory,chapter,knowledge,reference_section,level"
        slots = ",".join("?" for _ in codes)
        for row in self._execute(
            f"SELECT point_code,{fields} FROM knowledge_point_curriculums "
            f"WHERE point_code IN ({slots}) ORDER BY point_code,id", codes,
        ):
            path = dict(row)
            paths[path.pop("point_code")].append(path)
        return paths

    def association_group(self, question_id):
        question_id = _integer(question_id, "关联题目 ID")
        if "association_group_id" not in self.columns:
            return None
        row = self._execute("SELECT association_group_id FROM questions WHERE id=?", (question_id,)).fetchone()
        return str(row[0] or "").strip() or None if row else None

    def _search_rule_conditions(self, rules):
        normalized = normalize_question_search_rules(rules)
        if normalized:
            register_question_search_function(self.connection)
        clauses, params = [], []
        for fields, operator, keyword in normalized:
            matches = [_field_match(field, keyword, params, mask_images=True)
                       for field in fields if field in self.columns]
            match = " OR ".join(matches) or "0"
            check = "IS NOT TRUE" if operator == "exclude" else "IS TRUE"
            clauses.append(f"({match}) {check}")
        return clauses, params

    def _content_image_condition(self, expected):
        """Filter by visible stem references without probing the filesystem for every hit."""
        if type(expected) is not bool:
            raise ValueError("题干配图筛选须为布尔值")
        fields = [k for k in ("content", "answer_markdown", "review", "image_paths", "content_tikz_assets",
                              "answer_tikz_assets", "tikz_reference_image_path") if k in self.columns]

        def has_stem_image(*values):
            roles = self._asset_roles(dict(zip(fields, values)))
            return any("content" in uses for uses in roles.values())

        self.connection.create_function("mathbank_stem_image", len(fields), has_stem_image, deterministic=True)
        # Local inline destinations always contain static/. Bare attachments
        # and rendered TikZ pictures are checked by the same projection as details.
        possible = ["instr(CAST(q.content AS BLOB),CAST('static/' AS BLOB))>0"]
        possible.extend(f"q.{field} NOT IN ('','[]')" for field in ("image_paths", "content_tikz_assets")
                        if field in fields)
        columns = ",".join(f"q.{field}" for field in fields)
        return f"CASE WHEN {' OR '.join(possible)} THEN mathbank_stem_image({columns}) ELSE 0 END=?"

    def _selection(self, *, query="", source="", compulsory="", chapter="", knowledge="",
                   knowledge_point_codes=None, knowledge_query="", knowledge_point_mode="any",
                   knowledge_point_role="main", knowledge_point_status="all", qtype="", difficulty="",
                   related_to=None, version_code=None, search_rules=None, has_answer=None,
                   has_review=None, since=None, until=None, unlabeled=False, exclude_ids=None,
                   exclude_paper_ids=None, used_in_papers=None, exclude_related=False, has_content_images=None):
        version = self._version(version_code)
        query, source = _text(query, "关键词"), _text(source, "来源")
        knowledge_query = _text(knowledge_query, "知识点名称", 200)
        if knowledge_point_mode not in {"any", "all"}:
            raise ValueError("知识点匹配方式必须是 any 或 all")
        if knowledge_point_role not in {"main", "auxiliary", "all"}:
            raise ValueError("知识点角色必须是 main、auxiliary 或 all")
        if knowledge_point_status not in {"all", "confirmed", "suggested"}:
            raise ValueError("知识点状态必须是 all、confirmed 或 suggested")
        clauses, params, resolved_points = [], [], []
        fields = []
        if unlabeled and (knowledge_point_codes or knowledge_query or knowledge_point_status != "all"
                          or knowledge_point_role != "main" or knowledge_point_mode != "any"):
            raise ValueError("未标注筛选不能同时指定知识点、角色或状态")
        if source:
            clauses.append("q.source LIKE ? ESCAPE '\\'")
            params.append(_like(source))
        for field, value in (("question_type", qtype), ("difficulty", difficulty)):
            if value:
                clauses.append(f"q.{field}=?")
                params.append(_text(value, field, 100))
        path = {key: _text(value, key, 100) for key, value in
                (("compulsory", compulsory), ("chapter", chapter), ("knowledge", knowledge)) if value}
        if path:
            if version == self.active_version_code:
                clauses.extend(f"q.category_{field}=?" for field in path)
                params.extend(path.values())
            elif self._has("question_curriculums"):
                clauses.append("q.id IN (SELECT c.question_id FROM question_curriculums c WHERE "
                               "c.version_code=? AND " + " AND ".join(f"c.{field}=?" for field in path) + ")")
                params.extend([version, *path.values()])
            else:
                raise AgentReadError("当前题库没有指定教材版本的定位；不会切换全局教材设置")
        codes = self._point_codes(knowledge_point_codes)
        if codes or knowledge_query:
            if not self._has("knowledge_points", "question_knowledge_points"):
                raise AgentReadError("当前题库没有独立知识点标注")
            if knowledge_query:
                point_where, point_params = self._knowledge_sql(knowledge_query, version, "", "", "")
                resolved_points = [dict(row) for row in self._execute(
                    "SELECT k.code,k.name FROM knowledge_points k WHERE " + point_where + " ORDER BY k.name,k.code",
                    point_params,
                )]
                if len(resolved_points) > 64:
                    raise ValueError("知识点名称匹配超过64项，请先查询目录并选择明确编码")
                if not resolved_points:
                    clauses.append("0=1")
            explicit = list(codes)
            resolved_codes = [point["code"] for point in resolved_points]
            code_groups = []
            if explicit:
                code_groups.extend([[code] for code in explicit] if knowledge_point_mode == "all" else [explicit])
            if resolved_codes:
                # A broad name is a set of alternatives, even in explicit all-mode.
                code_groups.append(resolved_codes)
            for group in code_groups:
                placeholders = ",".join("?" for _ in group)
                restriction = f"r.point_code IN ({placeholders})"
                group_params = list(group)
                if knowledge_point_role != "all":
                    restriction += " AND r.role=?"
                    group_params.append(knowledge_point_role)
                if knowledge_point_status != "all":
                    restriction += " AND r.status=?"
                    group_params.append(knowledge_point_status)
                # Start at the point index, not a correlated lookup for every question.
                clauses.append("q.id IN (SELECT r.question_id FROM question_knowledge_points r WHERE "
                               + restriction + ")")
                params.extend(group_params)
        related_status = None
        if related_to is not None:
            related_to = _integer(related_to, "关联题目 ID")
            exists = self._execute("SELECT 1 FROM questions WHERE id=?", (related_to,)).fetchone()
            group = self.association_group(related_to)
            related_status = "not_found" if not exists else ("no_group" if not group else "found")
            if group:
                clauses.append("q.association_group_id=? AND q.id!=?")
                params.extend([group, related_to])
            else:
                clauses.append("0=1")
        add_paper_filters(self, clauses, params,
                          exclude_ids=_ids(exclude_ids) if exclude_ids is not None else None,
                          exclude_paper_ids=_ids(exclude_paper_ids, "试卷 ID") if exclude_paper_ids is not None else None,
                          used_in_papers=used_in_papers, exclude_related=exclude_related)
        add_content_filters(self, clauses, params, since=since, until=until, has_answer=has_answer,
                            has_review=has_review, unlabeled=unlabeled)
        if search_rules is not None:
            rule_clauses, rule_params = self._search_rule_conditions(search_rules)
            clauses.extend(rule_clauses)
            params.extend(rule_params)
        if query:
            fields = [field for field in ("category_compulsory", "category_chapter", "category_knowledge",
                      "content", "source", "tags", "answer_markdown", "review") if field in self.columns]
            clauses.append("(" + " OR ".join(_field_match(field, query, params) for field in fields) + ")")
        if has_content_images is not None:
            clauses.append(self._content_image_condition(has_content_images))
            params.append(has_content_images)
        matched_codes = set(codes) | {point["code"] for point in resolved_points}
        return Selection(clauses, params, version, query, fields, source, matched_codes,
                         resolved_points, related_to, related_status)

    def summarize(self, *, group_by=None, page=1, limit=20, **filters):
        page = _integer(page, "页码")
        selection = self._selection(**filters)
        result = grouped_counts(self, selection, group_by, page, limit)
        result.update(version_code=selection.version, active_version_code=self.active_version_code,
                      resolved_knowledge_points=selection.resolved_points)
        if selection.related_to is not None:
            result["related_status"] = selection.related_status
        return result

    def id_at_sequence(self, number):
        number = _integer(number, "题库题号")
        return self._ids_at_numbers([number]).get(number)

    def assistant_receipts(self, batch_id):
        """Recover committed assistant rows even if the local acknowledgement was interrupted."""
        if not self._has("document_import_receipts"):
            return []
        rows = self._execute(
            "SELECT card_id,question_id FROM document_import_receipts WHERE project_id=?",
            ("mcp:" + batch_id,),
        ).fetchall()
        sequence = self._number([row[1] for row in rows if row[1] is not None])
        return sorted(
            ({"number": int(card) + 1, "id": qid, "seq_num": sequence.get(qid), "deleted": qid is None}
             for card, qid in rows), key=lambda row: row["number"],
        )

    def assistant_saved_indices(self, batch_ids):
        """Read acknowledgements for the review list without ranking each question."""
        result = defaultdict(dict)
        if not batch_ids or not self._has("document_import_receipts"):
            return result
        for start in range(0, len(batch_ids), MAX_BATCH_SIZE):
            keys = ["mcp:" + key for key in batch_ids[start:start + MAX_BATCH_SIZE]]
            slots = ",".join("?" for _ in keys)
            rows = self._execute("SELECT project_id,card_id,question_id IS NULL FROM document_import_receipts "
                                 f"WHERE project_id IN ({slots})", keys)
            for project_id, index, deleted in rows:
                result[project_id[4:]][int(index)] = bool(deleted)
        return result

    def search(self, query="", source="", compulsory="", chapter="", knowledge="",
               knowledge_point_codes=None, knowledge_query="", knowledge_point_mode="any",
               knowledge_point_role="main", knowledge_point_status="all", qtype="", difficulty="",
               page=1, page_size=20, related_to=None, profile="candidate", include_answers=False,
               sort="desc", version_code=None, include_seq_num=True, *, search_rules=None,
               has_answer=None, has_review=None, since=None, until=None, unlabeled=False,
               sample_size=None, seed=None, numbers_only=False, _stream=False, _cli_limit=None,
               exclude_ids=None, exclude_paper_ids=None, used_in_papers=None, exclude_related=False,
               has_content_images=None):
        profile = self._profile(profile)
        page = _integer(page, "页码")
        page_size = _integer(page_size, "每页条数", 1, 100)
        selection = self._selection(
            query=query, source=source, compulsory=compulsory, chapter=chapter, knowledge=knowledge,
            knowledge_point_codes=knowledge_point_codes, knowledge_query=knowledge_query,
            knowledge_point_mode=knowledge_point_mode, knowledge_point_role=knowledge_point_role,
            knowledge_point_status=knowledge_point_status, qtype=qtype, difficulty=difficulty,
            related_to=related_to, version_code=version_code, search_rules=search_rules,
            has_answer=has_answer, has_review=has_review, since=since, until=until, unlabeled=unlabeled,
            exclude_ids=exclude_ids, exclude_paper_ids=exclude_paper_ids, used_in_papers=used_in_papers,
            exclude_related=exclude_related, has_content_images=has_content_images,
        )
        if sample_size is not None:
            if page != 1 or _cli_limit is not None or sort != "desc":
                raise ValueError("随机抽题不能与分页或排序组合")
            page_size = _integer(sample_size, "抽题数量", 1, MAX_BATCH_SIZE)
            total, ids, seed = sample_ids(self, selection, page_size, seed)
            pages = 1
        else:
            if seed is not None:
                raise ValueError("--seed 需配合 --sample 使用")
            if _cli_limit is not None:
                if _cli_limit != -1:
                    _integer(_cli_limit, "批量返回数量", MAX_BATCH_SIZE + 1)
                page_size = _cli_limit
            total, page, ids = self._search_ids(selection.clauses, selection.params, sort, page,
                                                page_size, include_seq_num or numbers_only)
            pages = 1 if page_size == -1 else max(1, (total + page_size - 1) // page_size)
        if numbers_only:
            ranks = self._number(ids)
            items = ({"seq_num": ranks[qid]} for qid in ids)
        else:
            items = self._search_items(ids, selection, profile, include_answers, include_seq_num)
        result = {"items": items if _stream else list(items), "total": total,
                  "page": page, "page_size": page_size,
                  "total_pages": pages, "next_page": page + 1 if page < pages else None,
                  "truncated": len(ids) < total if _cli_limit is not None or sample_size else page < pages,
                  "profile": "numbers" if numbers_only else profile, "version_code": selection.version,
                  "active_version_code": self.active_version_code,
                  "resolved_knowledge_points": selection.resolved_points}
        if sample_size is not None:
            result.update(sample_size=sample_size, seed=seed)
        if related_to is not None:
            result.update(related_to=related_to, related_status=selection.related_status)
        return result

    def _search_items(self, ids, selection, profile, include_answers, include_seq_num):
        """Yield one projected batch at a time while the caller owns the snapshot."""
        query, fields, source = selection.query, selection.fields, selection.source
        matched_codes, version = selection.matched_codes, selection.version
        folded = query.casefold()
        for start in range(0, len(ids), MAX_BATCH_SIZE):
            rows = self._rows_by_id(ids[start:start + MAX_BATCH_SIZE])
            batch = self._project_rows(rows, profile, include_answers, version, include_seq_num)
            for item, row in zip(batch, rows):
                reasons = []
                if query:
                    reasons.extend({"field": field, "query": query} for field in fields
                                   if folded in str(row[field] or "").casefold())
                if source:
                    reasons.append({"field": "source", "query": source})
                if matched_codes:
                    reasons.extend({"field": "knowledge_points", "code": point["code"], "name": point["name"]}
                                   for point in item["knowledge_points"] if point["code"] in matched_codes)
                item["match_reasons"] = reasons
            yield from batch

    def _search_ids(self, clauses, params, sort, page, size, number):
        """Freeze narrow IDs once before fetching any question text or evidence."""
        if sort not in {"asc", "desc", "id_asc", "id_desc"}:
            raise ValueError("排序必须是 asc、desc、id_asc 或 id_desc")
        direction = "DESC" if sort.endswith("desc") else "ASC"
        by_id = sort.startswith("id_")
        custom = self._uses_display_order()
        oversized = size == -1 or size > MAX_BATCH_SIZE
        offset = (page - 1) * size
        if not clauses:
            total = self._execute("SELECT count(*) FROM questions").fetchone()[0]
            if oversized:
                page = 1 if size == -1 else min(page, max(1, (total + size - 1) // size))
                offset = (page - 1) * size
            ids = self._id_window(sort, total, offset, size)
            matches_sequence = not by_id if custom else by_id or "created_at" not in self.columns
            if number and matches_sequence:
                for i, qid in enumerate(ids, offset):
                    self._sequences[qid] = total - i if direction == "DESC" else i + 1
                return total, page, ids
        else:
            where = " AND ".join(clauses)
            key = "q.id"
            if not by_id and custom:
                key = "coalesce(q.display_order,q.id)" if self._mixed_order else "q.display_order"
            elif not by_id and "created_at" in self.columns:
                key = "q.created_at"
            order = f" ORDER BY {key} {direction},q.id {direction}"
            if oversized:
                # Historical large pages clamp to the last page. Only IDs, never
                # whole question rows, are collected before the boundary is known.
                ids = [row[0] for row in self._execute(
                    "SELECT q.id FROM questions q WHERE " + where + order, params)]
                total = len(ids)
                if size != -1:
                    page = min(page, max(1, (total + size - 1) // size))
                    ids = ids[(page - 1) * size:page * size]
            elif offset and offset < (1 << 63) and sqlite3.sqlite_version_info >= (3, 35):
                # A page past the end still needs the true count. Reuse the
                # narrow matches instead of repeating an expensive text scan.
                rows = self._execute(
                    f"WITH hits AS MATERIALIZED (SELECT q.id, {key} AS k FROM questions q WHERE {where}) "
                    "SELECT totals.n, p.id FROM (SELECT count(*) AS n FROM hits) totals "
                    f"LEFT JOIN (SELECT * FROM hits ORDER BY k {direction},id {direction} LIMIT ? OFFSET ?) p "
                    f"ON 1 ORDER BY p.k {direction},p.id {direction}", [*params, size, offset],
                ).fetchall()
                total = rows[0][0]
                ids = [row[1] for row in rows if row[1] is not None]
            elif sqlite3.sqlite_version_info >= (3, 25) and offset < (1 << 63):
                # Counting over the match set saves the second full-text scan.
                rows = self._execute("SELECT q.id,count(*) OVER () FROM questions q WHERE " +
                                     where + order + " LIMIT ? OFFSET ?", [*params, size, offset]).fetchall()
                ids = [row[0] for row in rows]
                total = rows[0][1] if rows else (None if offset else 0)
            else:
                ids, total = [], None
            if total is None:
                total = self._execute("SELECT count(*) FROM questions q WHERE " + where, params).fetchone()[0]
                if offset < total:
                    ids = [row[0] for row in self._execute("SELECT q.id FROM questions q WHERE " +
                           where + order + " LIMIT ? OFFSET ?", [*params, size, offset])]
        if number and len(ids) > MAX_RANK_TARGETS:
            self._number_all()
        elif number and len(ids) > MAX_BATCH_SIZE:
            self._number(ids)
        return total, page, ids

    def _rows_by_id(self, ids):
        if not ids:
            return []
        slots = ",".join("?" for _ in ids)
        cursor = self._execute(f"SELECT * FROM questions WHERE id IN ({slots})", ids)
        columns = [column[0] for column in cursor.description]
        rows = {row["id"]: dict(zip(columns, row)) for row in cursor}
        return [rows[qid] for qid in ids if qid in rows]

    def _profile(self, profile):
        if profile not in PROFILES:
            raise ValueError("读取层次必须是 candidate、teaching 或 evidence")
        return profile

    def _question_rows(self, ids, seq_nums):
        if seq_nums is None:
            requested = _ids(ids)
            ids_by_number = {qid: qid for qid in requested}
            lookup_key = "ids"
        else:
            if ids is not None:
                raise ValueError("请只指定题库题号或内部 ID")
            requested = _ids(seq_nums, "题库题号")
            ids_by_number = self._ids_at_numbers(requested)
            lookup_key = "seq_nums"

        question_ids = tuple(ids_by_number.values())
        rows = {row["id"]: row for row in self._rows_by_id(question_ids)}
        ordered_rows = []
        missing = []
        for number in requested:
            row = rows.get(ids_by_number.get(number))
            if row is None:
                missing.append(number)
            else:
                ordered_rows.append(row)
        return ordered_rows, {f"requested_{lookup_key}": requested, f"missing_{lookup_key}": missing}

    def get_questions(self, ids=None, profile="teaching", include_answers=True, version_code=None,
                      *, seq_nums=None, include_seq_num=True, include_paper_revision=False):
        profile = self._profile(profile)
        version = self._version(version_code)
        ordered_rows, lookup = self._question_rows(ids, seq_nums)
        items = self._project_rows(ordered_rows, profile, include_answers, version, include_seq_num)
        if include_paper_revision:
            # Saving another paper or renumbering the bank does not alter a question.
            # Keep the existing full revision hash untouched for explicit revisions.
            for row, item in zip(ordered_rows, items):
                fields = {k: v for k, v in row.items() if k not in ("usage_count", "display_order")}
                fields["points"] = [[point[k] for k in ("code", "name", "role", "status")]
                                    for point in item["knowledge_points"]]
                item["paper_revision_sha256"] = _revision(fields)
        return {"items": items,
                **lookup,
                "profile": profile, "version_code": version, "active_version_code": self.active_version_code}

    def _points(self, ids, placeholders, evidence):
        result = defaultdict(list)
        if not self._has("question_knowledge_points", "knowledge_points"):
            return result
        audit = "," + ",".join("r." + field for field in _AUDIT_FIELDS) if evidence else ""
        rows = self._execute(
            "SELECT r.question_id,k.code,k.name,r.role,r.status" + audit +
            " FROM question_knowledge_points r JOIN knowledge_points k ON k.code=r.point_code "
            f"WHERE r.question_id IN ({placeholders}) ORDER BY r.question_id,r.position,r.id", ids,
        )
        for row in rows:
            point = dict(row)
            qid = point.pop("question_id")
            if evidence:
                for field in _AUDIT_FIELDS:
                    point[field] = _json(point[field], point[field])
            result[qid].append(point)
        return result

    def _mappings(self, ids, placeholders):
        result = defaultdict(list)
        if not self._has("question_curriculums"):
            return result
        mappings = {}
        for row in self._execute(
            f"SELECT * FROM question_curriculums WHERE question_id IN ({placeholders}) "
            "ORDER BY question_id,version_code", ids,
        ):
            mapping = dict(row)
            mapping["sub_knowledge"] = []
            mappings[mapping["id"]] = mapping
            result[mapping["question_id"]].append(mapping)
        if mappings and self._has("question_sub_knowledge"):
            for row in self._execute(
                "SELECT s.curriculum_id,s.compulsory,s.chapter,s.knowledge "
                "FROM question_sub_knowledge s JOIN question_curriculums c ON c.id=s.curriculum_id "
                f"WHERE c.question_id IN ({placeholders}) ORDER BY s.curriculum_id,s.position,s.id", ids,
            ):
                child = dict(row)
                mappings[child.pop("curriculum_id")]["sub_knowledge"].append(child)
        return result

    def _references(self, rows_by_id, placeholders, sequences):
        result = defaultdict(list)
        if not self._has("question_references"):
            return result
        rows = self._execute(
            "SELECT r.*,target.id AS existing_target_id FROM question_references r "
            "LEFT JOIN questions target ON target.id=r.target_question_id "
            f"WHERE r.source_question_id IN ({placeholders}) ORDER BY r.source_question_id,r.field,r.start,r.id",
            tuple(rows_by_id),
        ).fetchall()
        if sequences is not None:
            sequences = self._number(row["existing_target_id"] for row in rows
                                     if row["existing_target_id"] is not None)
        for value in rows:
            item = dict(value)
            target_id = item.pop("existing_target_id")
            row = rows_by_id[item["source_question_id"]]
            text = str(row.get(item["field"]) or "")
            current = _hash(text) == item["field_sha256"] and text[item["start"]:item["end"]] == item["text"]
            if not current:
                status, reason = "stale", "source_text_changed"
            elif item["resolution_state"] == "resolved":
                status = "resolved" if target_id is not None else "target_deleted"
                reason = "" if status == "resolved" else "target_deleted"
            else:
                status, reason = "unresolved", item.get("reason", "")
            item.update(status=status, reason=reason)
            if sequences is not None:
                item["seq_num"] = sequences.get(target_id) if status == "resolved" else None
            result[row["id"]].append(item)
        return result

    def _source_labels(self, ids, placeholders):
        result = defaultdict(list)
        if self._has("question_source_labels"):
            for row in self._execute(
                "SELECT question_id,book_key,label_key,original_label FROM question_source_labels "
                f"WHERE question_id IN ({placeholders}) ORDER BY question_id,id", ids,
            ):
                label = dict(row)
                result[label.pop("question_id")].append(label)
        return result

    def _project_rows(self, rows, profile, include_answers, version, include_seq_num):
        if not rows:
            return []
        rows_by_id = {row["id"]: row for row in rows}
        ids = tuple(rows_by_id)
        placeholders = ",".join("?" for _ in ids)
        include_details = profile != "candidate"
        include_evidence = profile == "evidence"
        sequences = self._number(ids) if include_seq_num else None
        points = self._points(ids, placeholders, include_evidence)
        mappings = (self._mappings(ids, placeholders)
                    if include_details or version != self.active_version_code else {})
        references = self._references(rows_by_id, placeholders, sequences) if include_details else {}
        labels = self._source_labels(ids, placeholders) if include_evidence else {}
        return [
            self._project(
                row, profile, include_answers, version,
                seq_num=sequences.get(qid) if sequences is not None else None,
                points=points.get(qid, []), mappings=mappings.get(qid, []),
                references=references.get(qid, []), source_labels=labels.get(qid, []),
            )
            for qid, row in rows_by_id.items()
        ]

    def _project(self, row, profile, include_answers, version, *, seq_num,
                 points, mappings, references, source_labels):
        content = str(row.get("content") or "")
        positions = {} if self.include_role_indices and profile != "candidate" else None
        asset_roles = self._asset_roles(row, positions)
        item = {"seq_num": seq_num} if seq_num is not None else {}
        item.update({key: row.get(key, "") for key in (
            "id", "question_type", "category_compulsory", "category_chapter", "category_knowledge",
            "difficulty", "source", "association_group_id", "tags", "created_at",
        )})
        item.update(
            content_sha256=_hash(content),
            revision_sha256=_revision(row),
            has_answer=bool(str(row.get("answer_markdown") or "").strip()),
            has_review=bool(str(row.get("review") or "").strip()),
            image_count=len(asset_roles), has_images=bool(asset_roles),
            knowledge_points=points,
            version_code=version, active_version_code=self.active_version_code,
            quality={"content_verification": "unknown", "answer_verification": "unknown"},
        )
        if version != self.active_version_code:
            mapping = next((value for value in mappings if value["version_code"] == version), None)
            for key in ("compulsory", "chapter", "knowledge"):
                item["category_" + key] = mapping.get(key) if mapping else None
            item["curriculum_mapping_found"] = mapping is not None
        if profile == "candidate":
            preview = " ".join(strip_source_attribution_comment(content).split())
            item["content_preview"] = preview[:320] + ("…" if len(preview) > 320 else "")
            item["content_truncated"] = len(preview) > 320
            return item
        assets = self._assets(asset_roles, positions)
        item.update(content=content, review=str(row.get("review") or ""),
                    curriculum_mappings=mappings, question_references=references,
                    assets=assets, image_paths=[asset["url"] for asset in assets
                                               if asset["url"] and "reference" not in asset["roles"]])
        for key in ("figure_align", "figure_align_custom", "figure_size", "usage_count"):
            item[key] = row.get(key)
        item["image_layouts"] = _json(row.get("image_layouts"), {})
        if include_answers:
            item["answer_markdown"] = str(row.get("answer_markdown") or "")
        if profile == "evidence":
            for key in ("tikz_code", "tikz_reference_image_path"):
                item[key] = row.get(key) or ""
            for key in ("content_tikz_assets", "answer_tikz_assets"):
                item[key] = _json(row.get(key), [])
            item["source_labels"] = source_labels
        return item

    def _asset_roles(self, row, positions=None):
        result = {}

        def add(path, role):
            if isinstance(path, str) and path.strip():
                path = path.strip()
                # The same URL with/without a leading slash is one asset.
                key = "/" + path.lstrip("/") if path.lstrip("/").startswith("static/") else path
                roles = result.setdefault(key, [])
                if role not in roles:
                    roles.append(role)
                    if positions is not None:
                        by_url = positions.setdefault(role, {})
                        by_url[key] = len(by_url) + 1

        for field, role in (("content", "content"), ("answer_markdown", "answer"), ("review", "review")):
            for path in embedded_question_assets(str(row.get(field) or "")):
                add(path, role)
        for field, role in (("content_tikz_assets", "content"), ("answer_tikz_assets", "answer")):
            values = _json(row.get(field), [])
            for value in values if isinstance(values, list) else []:
                if isinstance(value, dict):
                    add(value.get("image_path"), role)
                    add(value.get("reference_image_path"), "reference")
        add(row.get("tikz_reference_image_path"), "reference")
        paths = _json(row.get("image_paths"), [])
        for path in paths if isinstance(paths, list) else []:
            key = "/" + path.lstrip("/") if isinstance(path, str) and path.lstrip("/").startswith("static/") else path
            if isinstance(key, str) and key not in result:
                add(key, "content")  # Ordinary legacy attachment without a prose anchor.
        # Filter only after merging legacy paths, so a reference can never
        # re-enter as a normal attachment. Keep genuine dual-role figures.
        if not self.include_reference_images:
            return {key: [role for role in roles if role != "reference"]
                    for key, roles in result.items() if roles != ["reference"]}
        return result

    def _assets(self, asset_roles, positions=None):
        if not asset_roles:
            return []
        import mimetypes
        from mathbank.asset_security import AssetSecurityError, resolve_upload_asset
        from PIL import Image, UnidentifiedImageError

        result = []
        for reference, roles in asset_roles.items():
            item = {"url": None, "roles": roles, "exists": False, "status": "invalid_reference",
                    "width": None, "height": None, "media_type": None, "size_bytes": None}
            if positions is not None:
                item["role_indices"] = {role: positions[role][reference] for role in roles}
            try:
                # require_file=False is essential: the normal true branch may
                # restore quarantined assets, which is forbidden in a reader.
                path = resolve_upload_asset(reference, uploads_dir=self.uploads_dir,
                                            url_prefix=self.uploads_url_prefix, require_file=False)
                item["url"] = "/" + self.uploads_url_prefix + "/" + path.relative_to(self.uploads_dir).as_posix()
                if self.include_local_paths:
                    item["local_path"] = str(path)
                from mathbank.tiered_storage import readable_path, TieredStorageError
                try:
                    path = readable_path(path)
                except TieredStorageError:
                    item["status"] = "external_unavailable"
                    result.append(item)
                    continue
                item["exists"] = path.is_file()
                item["status"] = "missing" if not item["exists"] else "available"
                if item["exists"]:
                    item["size_bytes"] = path.stat().st_size
                    item["media_type"] = mimetypes.guess_type(path.name)[0]
                    try:
                        with Image.open(path) as image:
                            item["width"], item["height"] = image.size
                            item["media_type"] = Image.MIME.get(image.format, item["media_type"])
                    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
                        item["status"] = "invalid_image"
            except AssetSecurityError:
                pass
            except OSError:
                item["status"] = "unreadable"
            result.append(item)
        return result

    def _row_assets(self, row, role=None):
        positions = {} if self.include_role_indices else None
        roles = self._asset_roles(row, positions)
        if role is not None:
            roles = {url: [role] for url, uses in roles.items() if role in uses}
        return self._assets(roles, positions)

    def stems(self, *, ids=None, seq_nums=None, version_code=None):
        """Only the stem and its figures. Do not probe solution or review image files."""
        version = self._version(version_code)
        rows, lookup = self._question_rows(ids, seq_nums)
        sequences = self._number(row["id"] for row in rows)
        items = []
        for row in rows:
            assets = self._row_assets(row, "content")
            items.append({"id": row["id"], "seq_num": sequences[row["id"]], "content": row["content"],
                          "source": row.get("source", ""), "question_type": row.get("question_type", ""),
                          "revision_sha256": _revision(row), "assets": assets,
                          "image_count": len(assets), "has_images": bool(assets)})
        return {"items": items, **lookup, "profile": "student", "version_code": version,
                "active_version_code": self.active_version_code}

    def assets(self, ids=None, *, seq_nums=None, include_seq_num=False, role=None):
        rows, lookup = self._question_rows(ids, seq_nums)
        sequences = self._number(row["id"] for row in rows) if rows and include_seq_num else {}
        items = []
        for row in rows:
            qid = row["id"]
            item = {"seq_num": sequences[qid]} if include_seq_num else {}
            item.update(id=qid, assets=self._row_assets(row, role))
            items.append(item)
        return {"items": items, **lookup}

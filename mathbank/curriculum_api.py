"""Curriculum settings and the read-only catalogue used by the local question bank."""

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import ContextManager, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from mathbank.asset_security import write_private_text_atomic
from mathbank.curriculums import (
    build_curriculum_routing_index, build_default_metadata, get_curriculum_preset,
    load_curriculum, route_curriculum_location,
)
from mathbank.database import (
    KnowledgePointCurriculum, Question, QuestionCurriculum, QuestionKnowledgePoint,
    QuestionSubKnowledge, get_db,
)
from mathbank.knowledge_points import create_local_point, list_catalog
from mathbank.sub_knowledge import detect_curriculum_version


RENJIAO_A_CURRICULUM = load_curriculum("A")
RENJIAO_B_CURRICULUM = load_curriculum("B")
SUJIAO_CURRICULUM = load_curriculum("S")
HUJIAO_CURRICULUM = load_curriculum("H")

BOOK_ALIASES = {
    "选择性必修一": "选修一",
    "选择性必修二": "选修二",
    "选择性必修三": "选修三",
    "必修第一册": "必修一",
    "必修第二册": "必修二",
    "必修第三册": "必修三",
    "必修第四册": "必修四",
}


def _upgrade_saved_metadata(metadata):
    """Apply the supported difficulty and textbook-name upgrades in place."""
    changed = False
    if not any(item.get("value") == "normal" for item in metadata["difficulties"]):
        metadata["difficulties"].insert(1, {
            "value": "normal", "label": "常规题", "color": "text-blue-600 bg-blue-50 border-blue-200",
        })
        changed = True
    curriculum = {}
    for book, chapters in metadata["curriculum"].items():
        current_name = BOOK_ALIASES.get(book, book)
        curriculum[current_name] = chapters
        if current_name != book:
            changed = True
    if changed:
        metadata["curriculum"] = curriculum
    return changed


def heal_database_curriculum_names():
    """Normalize proven book aliases without deleting stored knowledge labels.

    Historical imports may use chapter-level or custom labels, and a mirror can
    belong to another textbook version.  Absence from the current preset is not
    evidence that a stored label is invalid.  Startup must preserve those values;
    classification changes belong to an explicit user edit or reviewed migration.
    """
    from mathbank.database import SessionLocal
    db = SessionLocal()
    try:
        updated_questions = 0
        for old, new in BOOK_ALIASES.items():
            res = db.query(Question).filter(Question.category_compulsory == old).update(
                {Question.category_compulsory: new}, synchronize_session=False
            )
            updated_questions += res

        updated_mappings = 0
        for old, new in BOOK_ALIASES.items():
            res = db.query(QuestionCurriculum).filter(QuestionCurriculum.compulsory == old).update(
                {QuestionCurriculum.compulsory: new}, synchronize_session=False
            )
            updated_mappings += res

        if updated_questions > 0 or updated_mappings > 0:
            db.commit()
            print(f"[Self-Healing DB] Migrated book aliases for {updated_questions} questions and {updated_mappings} mappings; preserved all knowledge labels.")
    except Exception as e:
        db.rollback()
        print(f"[Self-Healing DB Error] Failed to run database book names migration: {e}")
    finally:
        db.close()


def _restore_curriculum_mirrors(db, source_version, target_version, target_curriculum):
    # Read only classification columns and batch all related evidence.
    # Loading every full question or querying mirrors per row makes a
    # first switch unnecessarily expensive for a large local library.
    locations = db.query(Question.id, Question.category_compulsory,
                         Question.category_chapter, Question.category_knowledge).all()
    mirrors = {(row.question_id, row.version_code): row
               for row in db.query(QuestionCurriculum).filter(
                   QuestionCurriculum.version_code.in_((source_version, target_version))).all()}
    missing_ids = {row.id for row in locations if (row.id, target_version) not in mirrors}
    codes_by_question = {}
    if missing_ids:
        for question_id, point_code in db.query(
                QuestionKnowledgePoint.question_id, QuestionKnowledgePoint.point_code).filter(
                    QuestionKnowledgePoint.role == "main").all():
            if question_id in missing_ids:
                codes_by_question.setdefault(question_id, []).append(point_code)
        catalog_paths = [{"point_code": row.point_code, **row.to_dict()}
                         for row in db.query(KnowledgePointCurriculum).filter(
                             KnowledgePointCurriculum.version_code.in_((source_version, target_version))).all()]
        from mathbank.knowledge_points import get_curriculum_ancestors
        routing_index = build_curriculum_routing_index(
            catalog_paths, source_version, target_version, target_curriculum,
            target_ancestors=get_curriculum_ancestors(target_version),
        )
    switch_summary = {"source_version": source_version, "target_version": target_version,
                      "restored_existing": len(locations) - len(missing_ids),
                      "created": 0, "section": 0, "chapter": 0, "unclassified": 0,
                      "preserved_source_mirrors": 0}
    source_snapshots = []
    for question in locations:
        source_map = mirrors.get((question.id, source_version))
        if source_map is None:
            # A legacy main-table position is genuine source evidence;
            # freeze it before leaving so a later return is lossless.
            source_location = (question.category_compulsory, question.category_chapter, question.category_knowledge)
            source_snapshots.append({"question_id": question.id, "version_code": source_version,
                                     **dict(zip(("compulsory", "chapter", "knowledge"), source_location))})
            switch_summary["preserved_source_mirrors"] += 1
        else:
            source_location = (source_map.compulsory, source_map.chapter, source_map.knowledge)
        if question.id not in missing_ids:
            continue  # Existing empty or historical positions are user data.
        new_comp, new_chap, new_know = route_curriculum_location(
            *source_location, routing_index, point_codes=codes_by_question.get(question.id, ()),
        )
        db.add(QuestionCurriculum(question_id=question.id, version_code=target_version,
                                 compulsory=new_comp, chapter=new_chap, knowledge=new_know))
        switch_summary["created"] += 1
        switch_summary["section" if new_know else "chapter" if new_chap else "unclassified"] += 1
    if source_snapshots:
        # Core INSERT keeps explicit historical NULL values; ORM
        # defaults would otherwise turn those original values into "".
        db.execute(QuestionCurriculum.__table__.insert(), source_snapshots)
    return switch_summary


@dataclass
class CurriculumSettings:
    """Use the application's current cache, metadata path and shared write lock."""
    get_metadata: Callable[[], dict]
    replace_metadata: Callable[[dict], None]
    get_metadata_path: Callable[[], str | Path]
    write_lock: ContextManager
    schedule_database_export: Callable

    def get_current_curriculum(self):
        return self.get_metadata().get("curriculum", RENJIAO_A_CURRICULUM)

    def get_active_version_code(self) -> str:
        return detect_curriculum_version(self.get_metadata())

    def require_expected_curriculum_version(self, expected_version_code):
        if expected_version_code is not None:
            expected = str(expected_version_code).strip().upper()
            if expected != self.get_active_version_code():
                raise HTTPException(status_code=409, detail="教材版本已切换，请重新载入分类后保存")

    def serialize_curriculum_write(self, function):
        """Bind a synchronous question write to one active textbook version."""
        @wraps(function)
        def serialized(*args, **kwargs):
            with self.write_lock:
                return function(*args, **kwargs)
        return serialized

    def load_or_init_metadata(self):
        metadata_path = Path(self.get_metadata_path())
        default_metadata = build_default_metadata("A")

        # Ensure backup directory exists
        metadata_path.parent.mkdir(parents=True, exist_ok=True)

        if metadata_path.exists():
            try:
                with metadata_path.open("r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict) and {"question_types", "difficulties", "curriculum"} <= loaded.keys():
                    if _upgrade_saved_metadata(loaded):
                        try:
                            write_private_text_atomic(
                                metadata_path,
                                json.dumps(loaded, ensure_ascii=False, indent=2),
                            )
                            print(f"[Metadata Self-Heal] Upgraded {metadata_path} with simplified book names and normal difficulty.")
                        except Exception as e:
                            print(f"[Metadata Self-Heal Error] Failed to write updated metadata: {e}")

                    self.replace_metadata(loaded)
                    print(f"[Metadata] Loaded custom metadata from {metadata_path}")
                    return
            except Exception as e:
                print(f"[Metadata Warning] Error loading {metadata_path}: {e}. Overwriting with default.")

        # Self-heal / initialize
        try:
            write_private_text_atomic(
                metadata_path,
                json.dumps(default_metadata, ensure_ascii=False, indent=2),
            )
            print(f"[Metadata] Initialized default metadata at {metadata_path}")
        except Exception as e:
            print(f"[Metadata Error] Could not write default metadata: {e}")

        self.replace_metadata(default_metadata)

    def route_chapter(self, comp: str, chap: str, know: str, target: str, *, target_curriculum=None,
                      routing_index=None, point_codes=()) -> tuple[str, str, str]:
        """Route only through exact directories and verified shared point paths."""
        if routing_index is None:
            if target_curriculum is None:
                if target == self.get_active_version_code():
                    target_curriculum = self.get_metadata().get("curriculum", {})
                else:
                    try:
                        target_curriculum = load_curriculum(target)
                    except ValueError:
                        return "", "", ""
            routing_index = build_curriculum_routing_index(
                [], self.get_active_version_code(), target, target_curriculum,
            )
        return route_curriculum_location(comp, chap, know, routing_index, point_codes=point_codes)

    def save_metadata_config(self, payload, background_tasks, db):
        # Keep question writes and concurrent switches on the same curriculum until
        # the transaction, file compensation and cache publication have finished.
        with self.write_lock:
            return self._save_metadata_config(payload, background_tasks, db)

    def _save_metadata_config(self, payload: dict, background_tasks: BackgroundTasks, db: Session):
        # Validation
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="请求 Payload 格式错误")

        for field in ["question_types", "difficulties", "curriculum"]:
            if field not in payload:
                raise HTTPException(status_code=400, detail=f"元数据配置缺少核心字段: '{field}'")

        # Simple validate question_types and difficulties lists
        if not isinstance(payload["question_types"], list) or not isinstance(payload["difficulties"], list):
            raise HTTPException(status_code=400, detail="question_types 或 difficulties 必须是数组列表")

        if not isinstance(payload["curriculum"], dict):
            raise HTTPException(status_code=400, detail="curriculum 必须是字典对象")

        try:
            target_version = detect_curriculum_version(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        # Newly saved customizations retain their identity even after chapter
        # titles are edited.  Existing files without it remain readable as before.
        payload = {**payload, "curriculum_version": target_version}

        old_metadata = self.get_metadata()
        metadata_path = Path(self.get_metadata_path())
        old_file_contents = (
            metadata_path.read_text(encoding="utf-8") if metadata_path.exists() else None
        )
        file_replaced = False
        transaction_committed = False
        switch_summary = None

        # Update the curriculum mirror and metadata as one compensated operation.
        try:
            source_version = self.get_active_version_code()
            # Incremental migration if curriculum version shifts
            if source_version != target_version:
                switch_summary = _restore_curriculum_mirrors(db, source_version, target_version, payload["curriculum"])
            # Batch update main questions table categories with target version values
            from sqlalchemy import text
            db.flush()
            db.execute(text("""
                UPDATE questions
                SET category_compulsory = (SELECT compulsory FROM question_curriculums WHERE question_id = questions.id AND version_code = :v),
                    category_chapter = (SELECT chapter FROM question_curriculums WHERE question_id = questions.id AND version_code = :v),
                    category_knowledge = (SELECT knowledge FROM question_curriculums WHERE question_id = questions.id AND version_code = :v)
                WHERE EXISTS (SELECT 1 FROM question_curriculums WHERE question_id = questions.id AND version_code = :v)
            """), {"v": target_version})

            write_private_text_atomic(
                metadata_path,
                json.dumps(payload, ensure_ascii=False, indent=2),
            )
            file_replaced = True
            db.commit()
            transaction_committed = True
        except Exception as e:
            db.rollback()
            if not transaction_committed:
                self.replace_metadata(old_metadata)
            if file_replaced and not transaction_committed:
                try:
                    if old_file_contents is None:
                        metadata_path.unlink(missing_ok=True)
                    else:
                        write_private_text_atomic(metadata_path, old_file_contents)
                except OSError as restore_error:
                    print(
                        "[Metadata] Failed to restore metadata after DB rollback "
                        f"(type={type(restore_error).__name__})."
                    )
            raise HTTPException(status_code=500, detail=f"保存元数据失败: {str(e)}")

        # Everything below is post-commit and must not change the successful save
        # into an error response or compensate already-durable database changes.
        self.replace_metadata(payload)
        print(
            f"[Metadata] Saved new custom metadata to {metadata_path} "
            f"(Detected version: {target_version})"
        )
        self.schedule_database_export(background_tasks, operation="save_metadata")
        return {"status": "success", "message": "元数据配置保存成功！",
                "curriculum_version": target_version, "classification_switch": switch_summary}


def _compulsory_sort_key(comp_name: str):
    if not comp_name or comp_name == "未分类":
        return (99, 99, comp_name or "")
    num_map = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '1': 1, '2': 2, '3': 3, '4': 4, '5': 5, '6': 6}
    is_comp = 0 if ("必修" in comp_name and "选" not in comp_name) else 1
    num = 99
    for k, v in num_map.items():
        if k in comp_name:
            num = min(num, v)
    return (is_comp, num, comp_name)


def _aggregate_stats(db):
    # Aggregate in SQLite. A custom difficulty still contributes to the total.
    counts = dict(db.query(Question.difficulty, func.count()).group_by(Question.difficulty).all())
    chapters = {}
    groups = db.query(
        Question.category_compulsory, Question.category_chapter, func.count()
    ).group_by(Question.category_compulsory, Question.category_chapter).order_by(func.min(Question.id))
    for book, chapter, count in groups:
        # NULL, empty strings and a literal fallback label can share one bucket.
        bucket = chapters.setdefault(book or "未分类", {})
        name = chapter or "未分章节"
        bucket[name] = bucket.get(name, 0) + count

    # Stored timestamps are UTC. Drop fractions before SQLite date arithmetic
    # so 15:59:59.999999 is never rounded into the next local day.
    day = func.date(func.substr(Question.created_at, 1, 19), "+8 hours")
    daily = db.query(day, func.count()).filter(Question.created_at.isnot(None)).group_by(day)
    return {
        "status": "success",
        "total_count": sum(counts.values()),
        **{key + "_count": counts.get(key, 0) for key in ("normal", "easy_error", "challenge", "qiangji")},
        "compulsory_chapter_counts": {k: chapters[k] for k in sorted(chapters, key=_compulsory_sort_key)},
        "daily_adds": {date: count for date, count in daily if date},
    }


def _library_stats(db):
    """Reuse one small dashboard summary only on its own unchanged connection."""
    connection = db.connection()
    raw = connection.connection.dbapi_connection
    # Never publish data read from an existing transaction: it can include
    # writes which are later rolled back, without changing total_changes again.
    if (not isinstance(raw, sqlite3.Connection) or raw.in_transaction
            or db.new or db.dirty or db.deleted):
        return _aggregate_stats(db)
    connection.exec_driver_sql("BEGIN")
    connection.exec_driver_sql("SELECT 1 FROM questions LIMIT 1").first()
    # data_version is meaningful only on the same SQLite connection. Pin its
    # read snapshot first, and detect the connection's own writes separately.
    stamp = (connection.exec_driver_sql("PRAGMA data_version").scalar_one(),
             connection.exec_driver_sql("PRAGMA schema_version").scalar_one(), raw.total_changes)
    key = "mathbank.dashboard_stats"
    prior, summary = connection.info.get(key, (None, None))
    if prior != stamp:
        summary = _aggregate_stats(db)
        chapters = summary["compulsory_chapter_counts"]
        if (len(summary["daily_adds"]) + sum(map(len, chapters.values())) <= 4096
                and raw.in_transaction and raw.total_changes == stamp[-1]):
            connection.info[key] = (stamp, summary)
        else:
            connection.info.pop(key, None)
    return {
        **summary,
        "daily_adds": summary["daily_adds"].copy(),
        "compulsory_chapter_counts": {
            book: counts.copy() for book, counts in summary["compulsory_chapter_counts"].items()
        },
    }


def create_curriculum_routers(settings: CurriculumSettings):
    """Return the three groups in their original application registration order."""
    knowledge_router = APIRouter()
    config_router = APIRouter()
    sources_router = APIRouter()

    @knowledge_router.get("/api/knowledge-points")
    def knowledge_point_catalog(
        q: str = "", version_code: Optional[str] = None,
        compulsory: str = "", chapter: str = "", knowledge: str = "",
        limit: int = 700, offset: int = 0, db: Session = Depends(get_db),
    ):
        try:
            return list_catalog(
                db, version_code=version_code or settings.get_active_version_code(), q=q,
                compulsory=compulsory, chapter=chapter, knowledge=knowledge,
                limit=limit, offset=offset,
            )
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @knowledge_router.post("/api/knowledge-points")
    def create_knowledge_point(
        payload: dict, background_tasks: BackgroundTasks,
        db: Session = Depends(get_db),
    ):
        settings.require_expected_curriculum_version(payload.get("expected_version_code"))
        try:
            result = create_local_point(db, payload)
            db.commit()
        except Exception as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail=f"创建知识点失败: {exc}") from exc
        settings.schedule_database_export(background_tasks, operation="create_knowledge_point")
        return result

    @config_router.get("/api/config/metadata")
    def get_metadata_config():
        return settings.get_metadata()

    @config_router.get("/api/config/sub-knowledge")
    def get_sub_knowledge_config(compulsory: str = None, chapter: str = None,
                                 knowledge: str = None, db: Session = Depends(get_db)):
        version = settings.get_active_version_code()
        filters = {"compulsory": compulsory, "chapter": chapter, "knowledge": knowledge}
        paths = set()
        for comp, chapters in settings.get_current_curriculum().items():
            if not isinstance(chapters, dict):
                continue
            for chap, leaves in chapters.items():
                if not isinstance(leaves, list):
                    continue
                for leaf in leaves:
                    if isinstance(leaf, str) and leaf.strip():
                        paths.add((comp, chap, leaf))
        existing = set(db.query(QuestionSubKnowledge.compulsory, QuestionSubKnowledge.chapter,
                                QuestionSubKnowledge.knowledge).join(QuestionCurriculum).filter(
                                    QuestionCurriculum.version_code == version).all())
        paths.update(existing)
        def matching(path):
            return all(not value or path[index] == value for index, value in enumerate(filters.values()))
        def as_dict(path):
            return dict(zip(("compulsory", "chapter", "knowledge"), path))
        return {
            "version_code": version,
            "sub_knowledge": [as_dict(path) for path in sorted(paths) if matching(path)],
            "existing_sub_knowledge": [as_dict(path) for path in sorted(existing) if matching(path)],
        }

    @config_router.get("/api/config/curriculum-presets/{version}")
    def get_curriculum_preset_config(version: str):
        try:
            return get_curriculum_preset(version)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @config_router.post("/api/config/metadata")
    def save_metadata_config(
        payload: dict,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db),
    ):
        return settings.save_metadata_config(payload, background_tasks, db)

    @config_router.get("/api/stats")
    def get_db_stats(db: Session = Depends(get_db)):
        try:
            return _library_stats(db)
        except Exception as e:
            return JSONResponse(
                content={"status": "error", "message": f"获取统计数据失败: {str(e)}"},
                status_code=500
            )

    @config_router.get("/api/categories")
    def list_categories(db: Session = Depends(get_db)):
        # Initialize with predefined curriculum
        hierarchy = {}
        for comp, chapters in settings.get_current_curriculum().items():
            hierarchy[comp] = {}
            for chap, sections in chapters.items():
                hierarchy[comp][chap] = list(sections)

        # Also fetch any custom entries from DB
        results = db.query(
            Question.category_compulsory,
            Question.category_chapter,
            Question.category_knowledge
        ).distinct().all()

        for comp, chap, know in results:
            if not comp:
                continue
            if comp not in hierarchy:
                hierarchy[comp] = {}
            if not chap:
                continue
            if chap not in hierarchy[comp]:
                hierarchy[comp][chap] = []
            if know and know not in hierarchy[comp][chap]:
                hierarchy[comp][chap].append(know)

        return hierarchy

    @sources_router.get("/api/sources")
    def get_sources(db: Session = Depends(get_db)):
        results = db.query(Question.source).distinct().all()
        sources = []
        for r in results:
            val = r[0]
            if val and val.strip():
                sources.append(val.strip())

        # Sort alphabetically (case-insensitive)
        sources.sort(key=str.lower)
        return sources

    return knowledge_router, config_router, sources_router

"""Recoverable image retention, usage-count repair and startup fingerprint backfill."""

import threading
import time
from pathlib import Path

from fastapi import BackgroundTasks

from mathbank.asset_lifecycle import quarantine_asset, serialize_asset_lifecycle
from mathbank.asset_security import resolve_upload_asset
from mathbank.curriculum_api import heal_database_curriculum_names
from mathbank.database import Question
from mathbank.question_duplicate_service import (
    fingerprint_for_question, rebuild_all_missing_fingerprints, upsert_question_fingerprint,
)
from mathbank.question_write_assets import QuestionWriteAssets


def _retain_unregistered_images(assets, referenced, directory, *, older_than, reason):
    root = Path(assets.uploads_dir)
    if not directory.exists():
        return 0
    retained = 0
    for path in directory.iterdir():
        if path.name.startswith(".") or not path.is_file() or path.resolve() in referenced:
            continue
        try:
            if path.stat().st_mtime < older_than:
                url = f"/{assets.upload_url_prefix}/{path.relative_to(root).as_posix()}"
                retained += int(quarantine_asset(
                    url, uploads_dir=assets.uploads_dir, url_prefix=assets.upload_url_prefix, reason=reason,
                ))
        except Exception:
            # A single unavailable file should not interrupt the rest of the scan.
            continue
    return retained


@serialize_asset_lifecycle
def clean_orphaned_images(assets: QuestionWriteAssets, projects):
    """Move unregistered images to recoverable retention while preserving project and question assets."""
    from mathbank.database import SessionLocal

    try:
        with SessionLocal() as db:
            referenced = assets.referenced_question_assets(db)
            if projects:
                for url in projects.referenced_assets():
                    referenced.add(resolve_upload_asset(
                        url, uploads_dir=assets.uploads_dir, url_prefix=assets.upload_url_prefix, require_file=False,
                    ))
            root = Path(assets.uploads_dir)
            now = time.time()
            retained = _retain_unregistered_images(
                assets, referenced, root, older_than=now - 3600, reason="startup-unregistered",
            )
            retained += _retain_unregistered_images(
                assets, referenced, root / "tmp", older_than=now - 600, reason="startup-temporary",
            )
            if retained:
                print(f"[Storage Retention] 已将 {retained} 个暂未登记图片移入可恢复保留区；原地址访问时自动恢复，未永久删除。")
    except Exception as exc:
        print(f"[Storage Cleanup Error] 执行静默图片净化时发生异常: {exc}")


def recalibrate_usage_counts():
    """自动校准全库题目的引用频次 usage_count，修正由于历史删除试卷遗留的计数差异"""
    try:
        from mathbank.database import SessionLocal, Question, PaperQuestion
        from sqlalchemy import func
        db = SessionLocal()
        try:
            actual_ref = db.query(func.count(PaperQuestion.id)).filter(
                PaperQuestion.question_id == Question.id
            ).correlate(Question).scalar_subquery()
            # One SQL statement sees current paper references and never loads
            # question text or the implicitly eager knowledge-point evidence.
            changed = db.query(Question).filter(
                func.coalesce(Question.usage_count, 0) != actual_ref
            ).update({Question.usage_count: actual_ref}, synchronize_session=False)
            if changed:
                db.commit()
        finally:
            db.close()
    except Exception as e:
        print(f"[Usage Calibration Error] {e}")


def schedule_question_fingerprint_retry(
    background_tasks: BackgroundTasks,
    *,
    question_id: int,
    operation: str,
    uploads_dir,
    upload_url_prefix,
) -> None:
    def retry_safely() -> None:
        from mathbank.database import SessionLocal

        retry_db = SessionLocal()
        try:
            question = retry_db.query(Question).filter(Question.id == question_id).first()
            if question is None:
                return
            fingerprint = fingerprint_for_question(
                question,
                uploads_dir=uploads_dir,
                url_prefix=upload_url_prefix,
            )
            upsert_question_fingerprint(retry_db, question, fingerprint)
            retry_db.commit()
        except Exception as exc:
            retry_db.rollback()
            print(
                f"[Duplicate Index] Post-commit retry failed for {operation} "
                f"(question_id={question_id}, type={type(exc).__name__}); "
                "startup backfill will retry."
            )
        finally:
            retry_db.close()

    try:
        background_tasks.add_task(retry_safely)
    except Exception as exc:
        print(
            f"[Duplicate Index] Retry scheduling failed for {operation} "
            f"(question_id={question_id}, type={type(exc).__name__}); "
            "startup backfill will retry."
        )


def start_startup_cleanup(automatic_backups, *, get_assets, get_document_projects, print_optional_tool_diagnostics):
    # Lifespan 已确保模块完整导入；再让出短暂时间给首屏请求。
    if automatic_backups.stop.wait(2.5):
        return
    try:
        recovery_ready = automatic_backups.run_once()
    except Exception as exc:
        print(f"[Backup Error] 定期完整备份失败: {type(exc).__name__}")
        print_optional_tool_diagnostics()
        return
    finally:
        threading.Thread(target=automatic_backups.poll, name="mathbank-automatic-backup", daemon=True).start()
    if automatic_backups.stop.is_set() or recovery_ready is False:
        return
    heal_database_curriculum_names()
    assets = get_assets()
    clean_orphaned_images(assets, get_document_projects())
    recalibrate_usage_counts()
    try:
        from mathbank.database import SessionLocal

        fingerprint_result = rebuild_all_missing_fingerprints(
            SessionLocal,
            uploads_dir=assets.uploads_dir,
            url_prefix=assets.upload_url_prefix,
            batch_size=250,
        )
        if fingerprint_result.get("backfilled"):
            print(
                "[Duplicate Index] Backfill complete: "
                f"{fingerprint_result['indexed']}/{fingerprint_result['total']}"
            )
    except Exception as exc:
        print(
            "[Duplicate Index] Background backfill failed "
            f"(type={type(exc).__name__}); duplicate checks will report partial coverage."
        )
    print_optional_tool_diagnostics()

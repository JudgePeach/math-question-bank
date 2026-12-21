"""Lightweight readiness checks used by launchers and release smoke tests."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys
from typing import Any

from sqlalchemy.engine import Engine

from mathbank.db_migrations import LATEST_SCHEMA_VERSION
from mathbank.paths import DATA_BACKUP_DIR, SYSTEM_GENERATED_DIR, UPLOADS_DIR


def readiness_report(
    engine: Engine,
    *,
    required_directories: tuple[Path, ...] | None = None,
) -> dict[str, Any]:
    checks: dict[str, Any] = {}
    errors: list[str] = []
    try:
        with engine.connect() as connection:
            checks["database"] = connection.exec_driver_sql("SELECT 1").scalar_one() == 1
            checks["schema_version"] = int(
                connection.exec_driver_sql("PRAGMA user_version").scalar_one()
            )
            checks["foreign_keys"] = bool(
                connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
            )
            checks["journal_mode"] = str(
                connection.exec_driver_sql("PRAGMA journal_mode").scalar_one()
            ).lower()
    except Exception as exc:
        checks["database"] = False
        errors.append(f"database: {type(exc).__name__}")

    directories = required_directories or (
        UPLOADS_DIR,
        DATA_BACKUP_DIR,
        SYSTEM_GENERATED_DIR,
    )
    directory_checks = {}
    for directory in directories:
        directory_checks[directory.name] = {
            "exists": directory.is_dir(),
        }
    checks["directories"] = directory_checks

    schema_ready = checks.get("schema_version") == LATEST_SCHEMA_VERSION
    database_name = engine.url.database
    persistent_sqlite = bool(
        engine.dialect.name == "sqlite"
        and database_name
        and database_name != ":memory:"
    )
    journal_mode = checks.get("journal_mode")
    journal_ready = not persistent_sqlite or journal_mode in {"wal", "delete"}
    checks["journal_fallback"] = bool(persistent_sqlite and journal_mode == "delete")
    directories_ready = all(
        result["exists"] for result in directory_checks.values()
    )
    ready = bool(
        checks.get("database")
        and checks.get("foreign_keys")
        and journal_ready
        and schema_ready
        and directories_ready
    )
    return {
        "status": "ready" if ready else "not_ready",
        "ready": ready,
        "checks": checks,
        "errors": errors,
    }


def print_startup_diagnostics():
    """打印不扫描 PATH、不阻塞就绪的基础启动诊断。"""
    from mathbank.paths import DATABASE_PATH, PROJECT_ROOT
    from mathbank.pdf_inspector_helper import is_pdf_inspector_available

    is_venv = sys.prefix != sys.base_prefix
    env_type = f"虚拟环境 ({os.path.basename(sys.prefix)})" if is_venv else "全局/系统环境"
    pdf_insp_ok = is_pdf_inspector_available()

    print("=" * 64, flush=True)
    print("      本地数学题库教研系统 (MathBank) 启动自检与诊断面板", flush=True)
    print("=" * 64, flush=True)
    print(f"  • Python 运行环境   : {sys.version.split()[0]} [{env_type}]", flush=True)
    print(f"  • Python 可执行路径 : {sys.executable}", flush=True)
    if is_venv:
        print(f"  • 虚拟环境根目录   : {sys.prefix}", flush=True)
    print(f"  • PDF Inspector 引擎: {'🚀 已就绪 (原生矢量试卷毫秒级直提)' if pdf_insp_ok else '⚠️ 未安装 (已自动平滑降级至 VLM 多模态 OCR)'}", flush=True)
    print("  • 可选排版工具   : 服务就绪后后台检测", flush=True)
    print(f"  • SQLite 本地数据库 : {DATABASE_PATH}", flush=True)
    print(f"  • 项目静态与根路径 : {PROJECT_ROOT}", flush=True)
    print("=" * 64, flush=True)


def print_optional_tool_diagnostics():
    """服务就绪后再扫描可选工具，避免慢 PATH 阻断启动。"""

    latex_engine = shutil.which("xelatex") or shutil.which("pdflatex")
    pandoc_path = os.getenv("MATHBANK_PANDOC_PATH", "").strip() or shutil.which("pandoc")
    try:
        import pymupdf  # noqa: F401

        pymupdf_status = "ready"
    except ImportError:
        pymupdf_status = "missing"
    print(
        "[Optional Tools] "
        f"latex={latex_engine or 'missing'}, "
        f"pandoc={pandoc_path or 'missing'}, "
        f"pymupdf={pymupdf_status}",
        flush=True,
    )

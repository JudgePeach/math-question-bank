"""Centralized, working-directory-independent paths for MathBank.

All persistent data and bundled resources are anchored to the project root so
the server and command-line tools behave identically regardless of the shell's
current working directory.
"""

import hashlib
import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MCP_SCRIPT = PROJECT_ROOT / "scripts" / "mathbank_mcp.py"
_CLAUDE_CONFIG = "claude_desktop_config.json"


def windows_claude_package_configs(home: Path) -> tuple[Path, ...]:
    """Known packaged Claude Desktop locations, without scanning other applications."""
    local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    families = ("Claude_pzs8sxrjxfjjc", "AnthropicPBC.Claude_fnn82j28hfe8t")
    return tuple(
        directory / _CLAUDE_CONFIG
        for family in families
        for directory in (
            local / "Claude-Data" / family.lower(),
            local / "Packages" / family / "LocalCache" / "Roaming" / "Claude",
        )
    )


def assistant_config_paths(home: Path, platform: str) -> dict[str, Path]:
    """Only these user-level desktop-client files may be edited by the local settings page."""
    if platform == "darwin":
        support = home / "Library" / "Application Support"
    elif platform == "win32":
        support = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
    else:
        support = home / ".config"
    return {
        "workbuddy": home / ".workbuddy" / "mcp.json",
        "antigravity": home / ".gemini" / "config" / "mcp_config.json",
        "codex": home / ".codex" / "config.toml",
        "claude_desktop": support / "Claude" / _CLAUDE_CONFIG,
        "claude_code": home / ".claude.json",
    }


def project_instance_id(root: Path = PROJECT_ROOT) -> str:
    """Identify this checkout over localhost without disclosing its path.

    This is a routing hint, not an authentication credential or a PID identity.
    Resolving aliases keeps a symlinked launcher on the same library instance.
    """
    canonical = os.path.normcase(str(Path(root).resolve()))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

STATIC_DIR = PROJECT_ROOT / "static"
STATIC_JS_DIR = STATIC_DIR / "js"
STATIC_CSS_DIR = STATIC_DIR / "css"
UPLOADS_DIR = STATIC_DIR / "uploads"
TEST_UPLOADS_DIR = STATIC_DIR / "test_uploads"

TEMPLATES_DIR = PROJECT_ROOT / "templates"
DATA_BACKUP_DIR = PROJECT_ROOT / "data_backup"
FULL_BACKUP_DIR = DATA_BACKUP_DIR / "snapshots"
AUTOMATIC_BACKUP_DIR = FULL_BACKUP_DIR / "automatic"
INCREMENTAL_BACKUP_DIR = DATA_BACKUP_DIR / "incremental"
PRE_RESTORE_BACKUP_DIR = DATA_BACKUP_DIR / "pre_restore"
SCHEMA_SNAPSHOT_DIR = DATA_BACKUP_DIR / "schema_snapshots"
SYSTEM_GENERATED_DIR = PROJECT_ROOT / ".system_generated"
MOBILE_LINK_DIR = SYSTEM_GENERATED_DIR / "mobile-link"
MOBILE_LINK_SOURCE = PROJECT_ROOT / "mobile-link"
MOBILE_LINK_BUILD = MOBILE_LINK_SOURCE / "build" / "runtime"
MOBILE_LINK_BUNDLE = PROJECT_ROOT / "mathbank" / "resources" / "mobile-link"


def mobile_link_toolchain() -> Path:
    """The optional, per-user cache populated by mobile-link/scripts/toolchain.py."""
    return Path.home() / ".cache" / "mathbank-link"


def mobile_link_profile(platform: str) -> Path:
    """Match the original Mac helper's os.UserConfigDir. Keep Windows keys local."""
    if platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "MathBank Link"
    if platform == "win32":
        directory = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        if directory.is_absolute():
            return directory / "MathBank Link"
    raise ValueError("Unavailable mobile profile")


MCP_WORKSPACE_DIR = SYSTEM_GENERATED_DIR / "assistant"
AUTOMATIC_BACKUP_ID = SYSTEM_GENERATED_DIR / "automatic_backup_id"
LOCAL_CONTENT_SOURCES_PATH = SYSTEM_GENERATED_DIR / "content_sources.local.json"
DOCUMENT_TASKS_DIR = SYSTEM_GENERATED_DIR / "document_tasks"
DOCUMENT_PROJECTS_DIR = SYSTEM_GENERATED_DIR / "document_projects"
RETAINED_UPLOADS_DIR = SYSTEM_GENERATED_DIR / "retained_uploads"
TIERED_STORAGE_DIR = SYSTEM_GENERATED_DIR / "tiered_storage"
TIERED_STORAGE_CONFIG = TIERED_STORAGE_DIR / "config.json"
RECEIVED_DOCUMENTS_DIR = SYSTEM_GENERATED_DIR / "received_documents"
EXPORT_PREFLIGHTS_DIR = SYSTEM_GENERATED_DIR / "export_preflights"

DATABASE_FILE = PROJECT_ROOT / "math_question_bank.db"
DATABASE_PATH = DATABASE_FILE
ENV_FILE = PROJECT_ROOT / ".env"
ENV_EXAMPLE_FILE = PROJECT_ROOT / ".env.example"

DIST_DIR = PROJECT_ROOT / "dist"
BUILD_CACHE_DIR = PROJECT_ROOT / ".build_cache"
CURRICULUMS_DIR = Path(__file__).resolve().parent / "resources" / "curriculums"
KNOWLEDGE_PROMPT_PROFILES_DIR = PROJECT_ROOT / "mathbank" / "resources" / "knowledge_prompt_profiles"


def project_path(*parts: str) -> Path:
    """Return an absolute path below the MathBank project root."""

    return PROJECT_ROOT.joinpath(*parts)


def sqlite_url(path: Path = DATABASE_FILE) -> str:
    """Build a cross-platform SQLAlchemy URL for an absolute SQLite path."""

    return f"sqlite:///{path.resolve().as_posix()}"

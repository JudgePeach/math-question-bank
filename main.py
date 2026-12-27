"""Compose the local MathBank application for the uvicorn main:app entry point."""

import asyncio
import atexit
import copy
import os
import sys
import threading
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from mathbank.storage_access import check_startup_storage

# Catch protected/readonly portable installs before locks, SQLite initialization
# or other domain modules create persistent runtime files. Heartbeats stay light.
IS_TESTING = "pytest" in sys.modules or any("pytest" in arg for arg in sys.argv)
if not IS_TESTING:
    check_startup_storage()

from fastapi import BackgroundTasks, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from mathbank.paths import ENV_FILE

# Freeze shared request policies only after the saved local environment is read.
load_dotenv(ENV_FILE)

from mathbank import document_docx_worker, document_pdf_worker, document_questions, library_maintenance, paper_parse
from mathbank.agent_api import create_agent_router
from mathbank.ai_question_api import create_classification_router, solve_router
from mathbank.asset_lifecycle import RetainedUploadStaticFiles, register_asset_store
from mathbank.asset_security import harden_private_path, resolve_upload_asset
from mathbank.background_export import DatabaseExportQueue, report_database_export_error, schedule_after_commit
from mathbank.backup import acquire_runtime_lock
from mathbank.curriculum_api import (
    CurriculumSettings,
    create_curriculum_routers,
    RENJIAO_A_CURRICULUM,
    RENJIAO_B_CURRICULUM,
    SUJIAO_CURRICULUM,
    HUJIAO_CURRICULUM,
)
from mathbank.database import engine, init_db
from mathbank.document_crop_api import create_document_crop_router
from mathbank.document_project_api import register_document_project_routes
from mathbank.document_project_runtime import DocumentProjectRuntime
from mathbank.document_project_service import DocumentProjectService, project_dispatch_guard
from mathbank.document_projects import DocumentProjectStore
from mathbank.document_task_api import DocumentTaskService, create_document_task_routers
from mathbank.document_task_store import DocumentTaskStore, DurableDocumentTasks
from mathbank.document_text_api import create_document_text_router, run_text_parsing_task
from mathbank.fillin import normalize_fillin_macro  # Used by the legacy migration CLI after app initialization.
from mathbank.health import print_startup_diagnostics, print_optional_tool_diagnostics
from mathbank.library_transfer_api import LibraryTransferService, create_library_transfer_router
from mathbank.mcp_import_api import create_mcp_import_router
from mathbank.mcp_setup_api import create_mcp_setup_router
from mathbank.mcp_review_api import create_mcp_review_router
from mathbank.mcp_workspace_api import create_mcp_workspace_router
from mathbank.mobile_link import draft_router, mobile_service
from mathbank.mobile_settings_api import create_mobile_settings_router
from mathbank.ocr_api import create_ocr_router, ocr_pdf_page_image
from mathbank.paper_api import create_paper_router
from mathbank.paper_export_api import create_paper_export_router
from mathbank.paper_selection_api import create_paper_selection_router
from mathbank.paths import (
    DATABASE_PATH,
    DATA_BACKUP_DIR,
    DOCUMENT_TASKS_DIR,
    DOCUMENT_PROJECTS_DIR,
    RETAINED_UPLOADS_DIR,
    STATIC_DIR,
    SYSTEM_GENERATED_DIR,
    TEST_UPLOADS_DIR,
    UPLOADS_DIR,
)
from mathbank.pdf_ocr_capacity import PdfOcrCapacity, configured_pdf_ocr_concurrency
from mathbank.processing_limits import LIMITS
from mathbank.question_duplicate_api import create_question_duplicate_router
from mathbank.question_delete_api import create_question_delete_router
from mathbank.question_search_index import QuestionSearchIndex
from mathbank.question_read_api import create_question_read_routers
from mathbank.question_write_api import create_question_write_routers
from mathbank.question_write_assets import QuestionWriteAssets
from mathbank.server_control import LocalServerControl
from mathbank.settings_api import create_settings_router
from mathbank.sync_helper import export_database_to_files
from mathbank.tiered_storage import StorageActivityMiddleware
from mathbank.tikz_api import create_tikz_router
from mathbank.workbench_api import create_workbench_router


# Hold the runtime lock before initializing the database.
harden_private_path(ENV_FILE)
_RUNTIME_LOCK = None if IS_TESTING else acquire_runtime_lock()
if _RUNTIME_LOCK is not None:
    atexit.register(_RUNTIME_LOCK.close)
init_db()
print_startup_diagnostics()


UPLOAD_DIR_REL = "static/test_uploads" if IS_TESTING else "static/uploads"
UPLOAD_DIR = str(TEST_UPLOADS_DIR if IS_TESTING else UPLOADS_DIR)
register_asset_store(UPLOAD_DIR, RETAINED_UPLOADS_DIR / ("test" if IS_TESTING else "uploads"))
os.makedirs(UPLOAD_DIR, exist_ok=True)
TMP_UPLOAD_DIR = os.path.join(UPLOAD_DIR, "tmp")
os.makedirs(TMP_UPLOAD_DIR, exist_ok=True)


DATABASE_EXPORT_QUEUE = DatabaseExportQueue(lambda: export_database_to_files(), on_error=report_database_export_error)
SEARCH_INDEX = None if IS_TESTING else QuestionSearchIndex(DATABASE_PATH, engine)
SERVER_CONTROL = LocalServerControl(state_dir=SYSTEM_GENERATED_DIR, engine=engine)
LOCAL_TOKEN = SERVER_CONTROL.token
SERVER_INSTANCE_ID = SERVER_CONTROL.instance_id


def _export_database(operation):
    if IS_TESTING:
        return export_database_to_files()
    return DATABASE_EXPORT_QUEUE.request(operation=operation)


def schedule_database_export(background_tasks: BackgroundTasks, *, operation: str) -> None:
    schedule_after_commit(background_tasks, operation=operation, export=_export_database)


def schedule_question_fingerprint_retry(background_tasks: BackgroundTasks, *, question_id: int, operation: str) -> None:
    library_maintenance.schedule_question_fingerprint_retry(
        background_tasks, question_id=question_id, operation=operation,
        uploads_dir=UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL,
    )


def clean_orphaned_images():
    return library_maintenance.clean_orphaned_images(_question_write_assets(), DOCUMENT_PROJECTS)


def start_startup_cleanup(automatic_backups):
    library_maintenance.start_startup_cleanup(
        automatic_backups, get_assets=_question_write_assets, get_document_projects=lambda: DOCUMENT_PROJECTS,
        print_optional_tool_diagnostics=print_optional_tool_diagnostics,
    )


def _question_write_assets():
    return QuestionWriteAssets(UPLOAD_DIR, UPLOAD_DIR_REL, TMP_UPLOAD_DIR)


# Curriculum settings and library services share the metadata write lock.
_METADATA_SAVE_LOCK = threading.Lock()
METADATA_FILE = str(DATA_BACKUP_DIR / ("custom_metadata_test.json" if IS_TESTING else "custom_metadata.json"))
METADATA_CACHE = {}


def _replace_metadata(value):
    global METADATA_CACHE
    METADATA_CACHE = value


CURRICULUM_SETTINGS = CurriculumSettings(
    get_metadata=lambda: METADATA_CACHE, replace_metadata=_replace_metadata,
    get_metadata_path=lambda: METADATA_FILE, write_lock=_METADATA_SAVE_LOCK,
    schedule_database_export=lambda tasks, **kwargs: schedule_database_export(tasks, **kwargs),
)
get_current_curriculum = CURRICULUM_SETTINGS.get_current_curriculum
get_active_version_code = CURRICULUM_SETTINGS.get_active_version_code
require_expected_curriculum_version = CURRICULUM_SETTINGS.require_expected_curriculum_version
serialize_curriculum_write = CURRICULUM_SETTINGS.serialize_curriculum_write
route_chapter = CURRICULUM_SETTINGS.route_chapter


LIBRARY_TRANSFER = LibraryTransferService(
    state_dir=SYSTEM_GENERATED_DIR, backup_dir=DATA_BACKUP_DIR, database_path=Path(DATABASE_PATH),
    uploads_dir=Path(UPLOAD_DIR), metadata_lock=_METADATA_SAVE_LOCK,
    get_active_version_code=lambda: get_active_version_code(),
    post_commit_export=lambda: _export_database("library_transfer"),
    schedule_database_export=lambda tasks, **kwargs: schedule_database_export(tasks, **kwargs),
)


# PDF and Word share one task manager and a bounded OCR pool.
PDF_CLOUD_ONLY = True
DOCUMENT_TASK_STORE = None if IS_TESTING else DocumentTaskStore(DOCUMENT_TASKS_DIR)
DOCUMENT_PROJECTS = None if IS_TESTING else DocumentProjectStore(DOCUMENT_PROJECTS_DIR)
DOCUMENT_TASK_INPUTS = {}
_DOCUMENT_PROJECT_STOP = threading.Event()
PDF_OCR_CAPACITY = PdfOcrCapacity(configured_pdf_ocr_concurrency())
PDF_OCR_SEMAPHORE = PDF_OCR_CAPACITY.auxiliary


def _document_project_service():
    if PDF_CLOUD_ONLY or DOCUMENT_PROJECTS is None:
        return None
    return DocumentProjectService(
        DOCUMENT_PROJECTS, DOCUMENT_TASKS,
        source_reader=lambda task_id, task: _document_task_service().read_source(task_id, task),
        asset_resolver=lambda url: resolve_upload_asset(url, uploads_dir=UPLOAD_DIR,
            url_prefix=UPLOAD_DIR_REL, require_file=False),
    )


def _sync_document_project(task_id, snapshot):
    service = _document_project_service()
    if service:
        service.sync(task_id, snapshot)


DOCUMENT_TASKS = DurableDocumentTasks(
    store=DOCUMENT_TASK_STORE,
    on_snapshot=_sync_document_project,
    transient_document_types={"pdf"} if PDF_CLOUD_ONLY else (),
    max_workers=LIMITS.document_workers,
    max_queue=LIMITS.document_queue,
    terminal_ttl_seconds=3600,
    temp_asset_cleanup=lambda paths: _delete_task_temp_assets(paths),
    record_cleanup=lambda task_id: DOCUMENT_TASK_INPUTS.pop(task_id, None),
)


CURRICULUM_SETTINGS.load_or_init_metadata()


def _document_task_service():
    return DocumentTaskService(
        tasks=DOCUMENT_TASKS, store=DOCUMENT_TASK_STORE, inputs=DOCUMENT_TASK_INPUTS,
        projects=DOCUMENT_PROJECTS, cloud_only=PDF_CLOUD_ONLY, get_curriculum=get_current_curriculum,
        get_project_service=_document_project_service, dispatch_project=_dispatch_document_project,
        run_pdf=run_pdf_parsing_task, run_docx=run_docx_parsing_task,
        run_text=partial(run_text_parsing_task, tasks=DOCUMENT_TASKS, get_curriculum=get_current_curriculum,
                         temp_upload_dir=TMP_UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL,
                         delete_temp_assets=_delete_task_temp_assets),
        delete_temp_assets=_delete_task_temp_assets,
    )


def parse_paper_text_internal(
    latex_content: str,
    generate_answers_bool: bool,
    *,
    diagnostics: dict | None = None,
    preserve_source_answers: bool = False,
    pdf_retry: bool = False,
    pdf_max_attempts: int = 2,
    check_cancelled=lambda: None,
    report_attempt=lambda _event: None,
    connection_retry: bool = True,
    model_config: str = "",
) -> list:
    return paper_parse.parse_paper_text_internal(
        latex_content, generate_answers_bool, get_current_curriculum=get_current_curriculum,
        diagnostics=diagnostics, preserve_source_answers=preserve_source_answers, pdf_retry=pdf_retry,
        pdf_max_attempts=pdf_max_attempts, check_cancelled=check_cancelled,
        report_attempt=report_attempt, connection_retry=connection_retry, model_config=model_config,
    )


def post_process_pdf_parsed_questions(
    parsed_questions: list, paper_title: str, task_id: str = None, ocr_results: list = None,
    *, source_body_preserved: bool = False, preserved_indices=None,
) -> list:
    return document_questions.post_process_pdf_parsed_questions(
        parsed_questions, paper_title, task_id, ocr_results,
        temp_upload_dir=TMP_UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL,
        source_body_preserved=source_body_preserved, preserved_indices=preserved_indices,
    )


def run_pdf_parsing_task(
    task_id: str,
    file_bytes: bytes,
    filename: str,
    generate_answers: bool = False,
    page_range: str = None,
    pdf_strategy: str = "native_preferred",
    pdf_verify_suspicions: bool = True,
    resume_state=None,
    split_retry=None,
    mineru_source=None,
    mineru_figures_only=False,
    whole_page_ocr_dpi=150,
    pdf_mineru_figures="system",
    pdf_ocr_engine="existing",
    pdf_parse_model="",
):
    return document_pdf_worker.run_pdf_parsing_task(
        task_id, file_bytes, filename, generate_answers, page_range, pdf_strategy,
        pdf_verify_suspicions, resume_state, split_retry, mineru_source,
        mineru_figures_only, whole_page_ocr_dpi, pdf_mineru_figures, pdf_ocr_engine, pdf_parse_model,
        tasks=DOCUMENT_TASKS, ocr_capacity=PDF_OCR_CAPACITY, uploads_dir=UPLOAD_DIR,
        temp_upload_dir=TMP_UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL, cloud_only=PDF_CLOUD_ONLY,
        get_curriculum=get_current_curriculum, parse_paper_text=parse_paper_text_internal,
        postprocess_questions=post_process_pdf_parsed_questions, ocr_page=ocr_pdf_page_image,
        delete_temp_assets=_delete_task_temp_assets,
    )


def _document_project_runtime():
    return DocumentProjectRuntime(_document_task_service(), _question_write_assets())


def _delete_task_temp_assets(paths: list) -> int:
    return _document_project_runtime().delete_task_assets(paths)


def run_docx_parsing_task(
    task_id: str,
    file_bytes: bytes,
    filename: str,
    generate_answers: bool = False,
    docx_verify_suspicions: bool = True,
    resume_state: dict | None = None,
):
    return document_docx_worker.run_docx_parsing_task(
        task_id, file_bytes, filename, generate_answers, docx_verify_suspicions, resume_state,
        tasks=DOCUMENT_TASKS, temp_upload_dir=TMP_UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL,
        verification_slot=PDF_OCR_SEMAPHORE, get_curriculum=get_current_curriculum,
        parse_paper=parse_paper_text_internal, postprocess_questions=post_process_pdf_parsed_questions,
        delete_temp_assets=_delete_task_temp_assets,
    )


@project_dispatch_guard(lambda: DOCUMENT_TASKS, lambda: DOCUMENT_PROJECTS)
def _dispatch_document_project(project_id, analyze=False):
    return _document_project_runtime().dispatch(project_id, analyze)


def _release_document_project_assets(urls):
    return _document_project_runtime().release_assets(urls)


def _maintain_document_projects():
    _document_project_runtime().maintain(_DOCUMENT_PROJECT_STOP)


@asynccontextmanager
async def app_lifespan(_app: FastAPI):
    """在模块完整导入后再启动低优先级维护任务。"""

    if IS_TESTING:
        yield
        return

    from mathbank.automatic_backup import AutomaticBackups
    from mathbank.tiered_storage import get_storage
    automatic_backups = AutomaticBackups.from_environment()
    tiered_storage = get_storage()
    if tiered_storage:
        def storage_busy():
            # Snapshot references without acquiring the task/lifecycle locks in
            # reverse order. Historical interrupted records have no live future.
            from mathbank.tiered_storage import document_workers_busy
            return document_workers_busy(DOCUMENT_TASKS._records)
        tiered_storage.start(busy=storage_busy)

    LIBRARY_TRANSFER.recover()
    DOCUMENT_TASKS.start_maintenance(interval_seconds=60.0)
    project_service = _document_project_service()
    if project_service:
        project_service.migrate_tasks(copy.deepcopy(get_current_curriculum()))
        _DOCUMENT_PROJECT_STOP.clear()
        threading.Thread(target=_maintain_document_projects, name="mathbank-project-cleanup", daemon=True).start()
    threading.Thread(
        target=start_startup_cleanup,
        args=(automatic_backups,),
        name="mathbank-post-startup-maintenance",
        daemon=True,
    ).start()
    try:
        async with mobile_service(_app, local_token=LOCAL_TOKEN, settings=CURRICULUM_SETTINGS,
                                  uploads_dir=UPLOAD_DIR, upload_prefix=UPLOAD_DIR_REL):
            yield
    finally:
        if SEARCH_INDEX is not None:
            await asyncio.to_thread(SEARCH_INDEX.close)
        await asyncio.to_thread(automatic_backups.close)
        if tiered_storage:
            await asyncio.to_thread(tiered_storage.close)
        _DOCUMENT_PROJECT_STOP.set()
        if LIBRARY_TRANSFER.started:
            await asyncio.to_thread(LIBRARY_TRANSFER.close)
        if DATABASE_EXPORT_QUEUE.started:
            await asyncio.to_thread(DATABASE_EXPORT_QUEUE.close)
        DOCUMENT_TASKS.shutdown(wait=False)


# Register routes in dispatch order. Fixed question paths precede dynamic IDs.
app = FastAPI(title="本地化数学题库管理系统 API", lifespan=app_lifespan)
app.add_middleware(StorageActivityMiddleware)
app.get("/api/storage/status")(SERVER_CONTROL.external_storage_status)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1",
        "http://localhost",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.middleware("http")(SERVER_CONTROL.security_and_heartbeat_middleware)
app.post("/api/heartbeat")(SERVER_CONTROL.api_heartbeat)

app.get("/healthz", include_in_schema=False)(SERVER_CONTROL.healthz)
app.include_router(create_workbench_router(
    local_token=LOCAL_TOKEN, server_instance_id=SERVER_INSTANCE_ID, is_pdf_cloud_only=lambda: PDF_CLOUD_ONLY,
    uploads_dir=UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL,
))
app.include_router(create_ocr_router(
    uploads_dir=UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL, verification_slot=PDF_OCR_SEMAPHORE,
))
app.include_router(solve_router)
app.include_router(create_settings_router(server_instance_id=SERVER_INSTANCE_ID))
app.include_router(create_mcp_setup_router())
app.include_router(create_mobile_settings_router(instance_id=SERVER_INSTANCE_ID))
app.include_router(create_mcp_workspace_router(
    temp_upload_dir=TMP_UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL, active_version=get_active_version_code,
))
app.include_router(create_mcp_review_router(
    settings=CURRICULUM_SETTINGS, service=LIBRARY_TRANSFER, get_assets=_question_write_assets,
    instance_id=SERVER_INSTANCE_ID,
))
app.include_router(create_mcp_import_router(
    settings=CURRICULUM_SETTINGS, service=LIBRARY_TRANSFER, get_assets=_question_write_assets,
    instance_id=SERVER_INSTANCE_ID,
))
app.include_router(create_tikz_router(
    uploads_dir=UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL, local_token=LOCAL_TOKEN,
))

_knowledge_router, _config_router, _sources_router = create_curriculum_routers(CURRICULUM_SETTINGS)
app.include_router(_knowledge_router)
app.include_router(create_library_transfer_router(LIBRARY_TRANSFER))
app.include_router(create_agent_router(
    database_path=lambda: DATABASE_PATH,
    uploads_dir=lambda: UPLOAD_DIR,
    metadata_path=lambda: Path(METADATA_FILE),
    active_version_code=lambda: get_active_version_code(),
))

_question_list_router, _question_detail_router, _question_associated_router = create_question_read_routers(
    search_index=SEARCH_INDEX,
    get_active_version_code=lambda: get_active_version_code(),
    metadata_lock=_METADATA_SAVE_LOCK,
)
app.include_router(_question_list_router)
app.include_router(create_question_duplicate_router(uploads_dir=UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL))
app.include_router(_question_detail_router)
_question_write_router, _association_write_router = create_question_write_routers(
    get_assets=_question_write_assets,
    get_document_projects=lambda: DOCUMENT_PROJECTS,
    get_active_version_code=lambda: get_active_version_code(),
    require_expected_curriculum_version=lambda expected: require_expected_curriculum_version(expected),
    serialize_curriculum_write=serialize_curriculum_write,
    schedule_database_export=lambda tasks, *, operation: schedule_database_export(tasks, operation=operation),
    schedule_question_fingerprint_retry=schedule_question_fingerprint_retry,
)
app.include_router(_question_write_router)
app.include_router(_question_associated_router)
app.include_router(_association_write_router)
app.include_router(create_question_delete_router(
    get_question_types=lambda: METADATA_CACHE.get("question_types", []),
    delete_unreferenced_assets=lambda db, paths: _question_write_assets().delete_unreferenced_question_assets(db, paths),
    schedule_database_export=lambda tasks, *, operation: schedule_database_export(tasks, operation=operation),
))
app.include_router(_config_router)

app.include_router(create_classification_router(
    get_current_curriculum=lambda: get_current_curriculum(),
    get_active_version_code=lambda: get_active_version_code(),
    uploads_dir=UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL,
))
app.include_router(create_document_text_router(
    get_current_curriculum=lambda: get_current_curriculum(), uploads_dir=UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL,
))
app.include_router(_sources_router)
app.post("/api/shutdown")(SERVER_CONTROL.shutdown_server)

app.include_router(create_document_crop_router(
    get_service=_document_task_service, uploads_dir=UPLOAD_DIR, upload_url_prefix=UPLOAD_DIR_REL,
))
app.include_router(create_paper_selection_router(
    metadata_lock=_METADATA_SAVE_LOCK,
    get_active_version_code=get_active_version_code,
    require_expected_curriculum_version=require_expected_curriculum_version,
))

_document_upload_router, _document_status_router = create_document_task_routers(get_service=_document_task_service)
app.include_router(_document_upload_router)
register_document_project_routes(
    app, get_service=_document_project_service, dispatch_project=_dispatch_document_project,
    release_assets=_release_document_project_assets,
)
app.include_router(_document_status_router)

app.include_router(create_paper_router(
    get_active_version_code=get_active_version_code,
    schedule_database_export=schedule_database_export,
))
app.include_router(draft_router())
app.include_router(create_paper_export_router(
    get_active_version_code=get_active_version_code,
    get_question_types=lambda: METADATA_CACHE.get("question_types", []),
    uploads_dir=UPLOAD_DIR,
    upload_url_prefix=UPLOAD_DIR_REL,
))

# The static mount follows every API route.
app.mount("/static", RetainedUploadStaticFiles(
    directory=str(STATIC_DIR), uploads_dir=UPLOAD_DIR, url_prefix=UPLOAD_DIR_REL,
), name="static")

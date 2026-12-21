import ast
import hashlib
import io
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from scripts import build_release, release_overlay


PROJECT_ROOT = Path(__file__).resolve().parents[1]

INTERNAL_TOOL_MODULE_NAMES = (
    "classification_proposals",
    "knowledge_backfill",
    "knowledge_backfill_apply",
    "association_batch",
    "question_exchange",
    "difficulty_batch",
)
INTERNAL_TOOL_MODULE_PATHS = tuple(
    f"{package}/{name}.py"
    for package in ("mathbank", "scripts")
    for name in INTERNAL_TOOL_MODULE_NAMES
) + (
    "scripts/difficulty_classify.py",
    "scripts/backfill_question_references.py",
    "mathbank/zhixue_archive_conversion.py",
    "scripts/zhixue_archive_preview.py",
    "scripts/zhixue_formula_check.js",
)
NON_RUNTIME_RELEASE_SCRIPT_PATHS = (
    "scripts/migrate_word_math_private_chars.py",
    "scripts/build_release.py",
    "scripts/build_mobile_link.py",
    "scripts/build_math_fonts.py",
)
INTERNAL_TOOL_FORBIDDEN_MEMBERS = (
    *INTERNAL_TOOL_MODULE_PATHS,
    *NON_RUNTIME_RELEASE_SCRIPT_PATHS,
    "scripts/resources/classification_proposal.example.json",
    "scripts/resources/nested/protocol.json",
    "scripts/resources/",
    "MathBank/Knowledge_Backfill.py",
    "Scripts/Resources/protocol.json",
    "Scripts/Resources/",
    "Scripts/Migrate_Word_Math_Private_Chars.py",
    "Scripts/Build_Release.py",
    "MathBank/Difficulty_Batch.py",
    "Scripts/Difficulty_Batch.py",
    "Scripts/Difficulty_Classify.py",
    "mathbank/difficulty_batch.py/",
    "scripts/difficulty_batch.py/",
    "scripts/difficulty_classify.py/",
    "scripts/backfill_question_references.py/",
    "Scripts/Backfill_Question_References.py",
    "tests/test_backfill_question_references.py",
    "tests/test_question_references_exchange.py",
    "tests/test_zhixue_archive_preview.py",
    "tests/test_zhixue_archive_conversion.py",
    "tests/test_zhixue_render_contract.py",
    "MathBank/Zhixue_Archive_Conversion.py",
    "Scripts/Zhixue_Archive_Preview.py",
    "Scripts/Zhixue_Formula_Check.js",
    "scripts/zhixue_formula_check.js/",
)


def _zip_bytes(name="payload.txt", content=b"verified"):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(name, content)
    return output.getvalue()


class _FakeResponse(io.BytesIO):
    def __init__(self, payload, url):
        super().__init__(payload)
        self._url = url

    def geturl(self):
        return self._url


def _minimal_x64_pe():
    """Build the small PE header needed by the pinned-DLL architecture check."""

    payload = bytearray(0x88)
    payload[:2] = b"MZ"
    pe_offset = 0x80
    payload[0x3C:0x40] = pe_offset.to_bytes(4, "little")
    payload[pe_offset : pe_offset + 4] = b"PE\0\0"
    payload[pe_offset + 4 : pe_offset + 6] = (0x8664).to_bytes(2, "little")
    return bytes(payload)


def test_runtime_downloads_have_fixed_sha256_and_default_tls():
    source = (PROJECT_ROOT / "scripts" / "build_release.py").read_text(
        encoding="utf-8"
    )
    assert "_create_unverified_context" not in source
    assert "_create_default_https_context" not in source
    assert "urlretrieve" not in source
    assert len(build_release.PYTHON_ZIP_SHA256) == 64
    assert len(build_release.NUGET_ZIP_SHA256) == 64
    assert len(build_release.MSVC_REDIST_VSIX_SHA256) == 64
    int(build_release.PYTHON_ZIP_SHA256, 16)
    int(build_release.NUGET_ZIP_SHA256, 16)
    int(build_release.MSVC_REDIST_VSIX_SHA256, 16)
    assert build_release.PYTHON_ZIP_URL.startswith("https://www.python.org/")
    assert build_release.NUGET_ZIP_URL.startswith("https://api.nuget.org/")
    assert build_release.MSVC_REDIST_VSIX_URL.startswith(
        "https://download.visualstudio.microsoft.com/"
    )
    assert build_release.MSVC_REDIST_PACKAGE_VERSION.startswith("14.51.")
    assert set(build_release.MSVC_RUNTIME_DLLS) == {
        "msvcp140.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
    }
    assert all(
        "/x64/Microsoft.VC145.CRT/" in member
        and "debug_nonredist" not in member
        for member, _digest in build_release.MSVC_RUNTIME_DLLS.values()
    )


def test_release_builder_print_literals_are_ascii_for_windows_consoles():
    source_path = PROJECT_ROOT / "scripts" / "build_release.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(source_path))
    violations = []

    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "print"
        ):
            continue
        for argument in node.args:
            for child in ast.walk(argument):
                if (
                    isinstance(child, ast.Constant)
                    and isinstance(child.value, str)
                    and not child.value.isascii()
                ):
                    violations.append((node.lineno, child.value))

    assert violations == [], (
        "Release builder print literals must remain ASCII-safe for Windows "
        f"CP1252/CP936 consoles: {violations}"
    )


def test_download_verified_rechecks_cache_and_replaces_atomically(tmp_path, monkeypatch):
    cache_path = tmp_path / "runtime.zip"
    cache_path.write_bytes(b"corrupt-cache")
    payload = _zip_bytes()
    expected = hashlib.sha256(payload).hexdigest()
    calls = []

    def fake_urlopen(request, timeout):
        calls.append((request.full_url, timeout))
        return _FakeResponse(payload, request.full_url)

    monkeypatch.setattr(build_release.urllib.request, "urlopen", fake_urlopen)
    result = build_release.download_verified(
        "https://downloads.example.test/runtime.zip",
        cache_path,
        expected,
        "test runtime",
    )
    assert Path(result).read_bytes() == payload
    assert calls == [("https://downloads.example.test/runtime.zip", 60)]
    assert not list(tmp_path.glob("*.download"))

    def unexpected_urlopen(*_args, **_kwargs):
        raise AssertionError("a verified cache must not be downloaded again")

    monkeypatch.setattr(build_release.urllib.request, "urlopen", unexpected_urlopen)
    build_release.download_verified(
        "https://downloads.example.test/runtime.zip",
        cache_path,
        expected,
        "test runtime",
    )


def test_download_verified_preserves_cache_when_replacement_fails(tmp_path, monkeypatch):
    cache_path = tmp_path / "runtime.zip"
    original = b"existing-invalid-cache"
    cache_path.write_bytes(original)
    expected = hashlib.sha256(_zip_bytes()).hexdigest()

    monkeypatch.setattr(
        build_release.urllib.request,
        "urlopen",
        lambda request, timeout: _FakeResponse(_zip_bytes(content=b"tampered"), request.full_url),
    )
    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        build_release.download_verified(
            "https://downloads.example.test/runtime.zip",
            cache_path,
            expected,
            "test runtime",
        )
    assert cache_path.read_bytes() == original
    assert not list(tmp_path.glob("*.download"))


def test_msvc_runtime_vsix_extracts_only_pinned_production_x64_files(
    tmp_path, monkeypatch
):
    runtime_members = {}
    archive_path = tmp_path / "runtime.vsix"
    for filename in ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        member = f"Contents/VC/Redist/MSVC/test/x64/Microsoft.VC145.CRT/{filename}"
        payload = _minimal_x64_pe()
        digest = hashlib.sha256(payload).hexdigest()
        runtime_members[filename] = (member, digest)
    with zipfile.ZipFile(archive_path, "w") as archive:
        for filename, (member, _digest) in runtime_members.items():
            archive.writestr(member, _minimal_x64_pe())
        archive.writestr(
            "Contents/VC/Redist/MSVC/test/debug_nonredist/msvcp140d.dll",
            _minimal_x64_pe(),
        )

    runtime_dir = tmp_path / "python"
    monkeypatch.setattr(build_release, "PYTHON_DIR", str(runtime_dir))
    monkeypatch.setattr(build_release, "MSVC_RUNTIME_DLLS", runtime_members)
    monkeypatch.setattr(
        build_release,
        "download_verified",
        lambda *_args, **_kwargs: str(archive_path),
    )

    build_release.download_and_extract_msvc_runtime()

    assert {path.name for path in runtime_dir.glob("*.dll")} == set(runtime_members)
    assert not any("debug" in path.name.casefold() for path in runtime_dir.iterdir())
    assert (runtime_dir / build_release.MSVC_RUNTIME_NOTICE_NAME).is_file()


def test_msvc_runtime_vsix_rejects_missing_pinned_member(tmp_path, monkeypatch):
    member = "Contents/VC/Redist/MSVC/test/x64/Microsoft.VC145.CRT/msvcp140.dll"
    payload = _minimal_x64_pe()
    digest = hashlib.sha256(payload).hexdigest()
    archive_path = tmp_path / "missing-runtime.vsix"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("placeholder.txt", "missing runtime")

    monkeypatch.setattr(build_release, "PYTHON_DIR", str(tmp_path / "python"))
    monkeypatch.setattr(
        build_release, "MSVC_RUNTIME_DLLS", {"msvcp140.dll": (member, digest)}
    )
    monkeypatch.setattr(
        build_release,
        "download_verified",
        lambda *_args, **_kwargs: str(archive_path),
    )

    with pytest.raises(RuntimeError, match="missing production member"):
        build_release.download_and_extract_msvc_runtime()


@pytest.mark.parametrize("digest", ["", "abc", "g" * 64, "0" * 63])
def test_verify_sha256_fails_closed_without_valid_pin(tmp_path, digest):
    payload = tmp_path / "payload"
    payload.write_bytes(b"content")
    with pytest.raises(RuntimeError, match="no valid pinned SHA-256"):
        build_release.verify_sha256(payload, digest, "payload")


def test_cross_platform_requirements_are_locked_and_target_explicit():
    runtime_lines = (PROJECT_ROOT / "requirements.txt").read_text(
        encoding="utf-8"
    ).splitlines()
    package_lines = [
        line.strip()
        for line in runtime_lines
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert package_lines
    pillow_markers = {
        'pillow==12.3.0; python_version < "3.11"',
        'pillow==13.0.0; python_version >= "3.11"',
    }
    assert pillow_markers.issubset(package_lines)
    assert all("==" in line and (";" not in line or line in pillow_markers) for line in package_lines)
    assert "colorama==0.4.6" in package_lines
    assert "greenlet==3.5.4" in package_lines

    dev_lines = (PROJECT_ROOT / "requirements-dev.txt").read_text(
        encoding="utf-8"
    ).splitlines()
    dev_packages = [
        line.strip()
        for line in dev_lines
        if line.strip()
        and not line.lstrip().startswith(("#", "-r", "--requirement"))
    ]
    assert all("==" in line and ";" not in line for line in dev_packages)
    # Mobile Link uses HTTPX2 for in-process requests. Starlette TestClient
    # also uses it through the runtime requirements included above.
    assert {"httpx2==2.7.0", "httpcore2==2.7.0", "truststore==0.10.4"}.issubset(package_lines)
    # Python 3.10 now parses the Codex profile at runtime.
    assert "tomli==2.4.1" in package_lines
    assert {
        "iniconfig==2.3.0",
        "packaging==26.3",
        "pluggy==1.6.0",
        "pygments==2.20.0",
    }.issubset(dev_packages)

    windows_requirements = (PROJECT_ROOT / "requirements-windows.txt").read_text(
        encoding="utf-8"
    )
    windows_lines = {
        line.strip() for line in windows_requirements.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert all("==" in line and ";" not in line for line in windows_lines)
    assert windows_lines == (set(package_lines) - pillow_markers) | {"pillow==12.3.0"}
    build_release.validate_target_requirements()


def test_windows_runtime_layout_requires_platform_transitive_dependencies(tmp_path):
    required_paths = (
        "python/python.exe",
        "python/python310._pth",
        "python/_sqlite3.pyd",
        "python/sqlite3.dll",
        "python/site-packages/fastapi",
        "python/site-packages/uvicorn",
        "python/site-packages/sqlalchemy",
    )
    for relative_path in required_paths:
        path = tmp_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix:
            path.touch()
        else:
            path.mkdir()
    (tmp_path / "python" / "python310._pth").write_text(
        "python310.zip\n.\n..\nsite-packages\nimport site\n",
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError) as exc_info:
        build_release.validate_windows_runtime(tmp_path)

    message = str(exc_info.value)
    assert "greenlet" in message
    assert "colorama" in message
    assert "pymupdf" in message
    assert "msvcp140.dll" in message


def test_embedded_python_path_includes_application_root(tmp_path, monkeypatch):
    runtime = tmp_path / "python"
    runtime.mkdir()
    path_file = runtime / "python310._pth"
    path_file.write_text(
        "python310.zip\n.\n\n#import site\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(build_release, "PYTHON_DIR", str(runtime))

    build_release.configure_python_path()

    assert path_file.read_text(encoding="utf-8").splitlines() == [
        "python310.zip",
        ".",
        "..",
        "site-packages",
        "",
        "import site",
    ]


@pytest.mark.parametrize("include_app_root", [False, True])
def test_windows_runtime_application_root_and_cache_safety(tmp_path, monkeypatch, include_app_root):
    required_paths = (
        "python/python.exe",
        "python/_sqlite3.pyd",
        "python/sqlite3.dll",
        "python/site-packages/fastapi",
        "python/site-packages/uvicorn",
        "python/site-packages/sqlalchemy",
        "python/site-packages/greenlet",
        "python/site-packages/colorama",
        "python/site-packages/pymupdf",
        "python/site-packages/pdf_inspector",
        f"python/{build_release.MSVC_RUNTIME_NOTICE_NAME}",
        *(f"python/{name}" for name in build_release.MSVC_RUNTIME_DLLS),
    )
    for relative_path in required_paths:
        path = tmp_path / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix:
            path.touch()
        else:
            path.mkdir()
    (tmp_path / "python" / "python310._pth").write_text(
        "python310.zip\n.\n" + ("..\n" if include_app_root else "") + "site-packages\nimport site\n",
        encoding="utf-8",
    )

    if not include_app_root:
        with pytest.raises(RuntimeError, match="cannot import the application root"):
            build_release.validate_windows_runtime(tmp_path)
        return

    from types import SimpleNamespace

    calls = []
    real_check_call = subprocess.check_call
    (tmp_path / "cache_probe.py").write_text("value = 1\n", encoding="utf-8")

    def run_cache_probe(command, *, cwd):
        calls.append(command)
        # Execute the smoke command's interpreter flags with a portable import.
        real_check_call([sys.executable, *command[1:-1], "import cache_probe"], cwd=cwd)

    with monkeypatch.context() as patch:
        patch.setattr(build_release, "os", SimpleNamespace(name="nt"))
        patch.setattr(build_release.subprocess, "check_call", run_cache_probe)
        build_release.validate_windows_runtime(tmp_path)
    assert len(calls) == 1
    assert not list(tmp_path.rglob("*.pyc"))
    assert not list(tmp_path.rglob("__pycache__"))


def test_windows_launcher_builder_forces_crlf_on_every_host(tmp_path, monkeypatch):
    source_root = tmp_path / "source"
    build_root = tmp_path / "build"
    source_root.mkdir()
    source_launcher = source_root / build_release.WINDOWS_LAUNCHER_NAME
    source_launcher.write_bytes(b"@echo off\nset value=1\nexit /b 0\n")
    monkeypatch.setattr(build_release, "BASE_DIR", str(source_root))
    monkeypatch.setattr(build_release, "BUILD_DIR", str(build_root))

    build_release.create_launcher()

    built_launcher = build_root / build_release.WINDOWS_LAUNCHER_NAME
    payload = built_launcher.read_bytes()
    assert payload == b"@echo off\r\nset value=1\r\nexit /b 0\r\n"
    build_release.validate_windows_launcher(built_launcher)


def test_windows_launcher_builder_rejects_non_ascii_source(tmp_path, monkeypatch):
    source_root = tmp_path / "source"
    source_root.mkdir()
    (source_root / build_release.WINDOWS_LAUNCHER_NAME).write_bytes(
        "@echo off\necho 启动\n".encode("utf-8")
    )
    monkeypatch.setattr(build_release, "BASE_DIR", str(source_root))
    monkeypatch.setattr(build_release, "BUILD_DIR", str(tmp_path / "build"))

    with pytest.raises(RuntimeError, match="ASCII bytes only"):
        build_release.create_launcher()


@pytest.mark.parametrize(
    "payload",
    [
        b"@echo off\nexit /b 0\n",
        b"@echo off\r\nexit /b 0\n",
        b"\xef\xbb\xbf@echo off\r\nexit /b 0\r\n",
        "@echo off\r\necho 启动\r\n".encode("utf-8"),
    ],
)
def test_windows_launcher_guard_rejects_lf_mixed_bom_and_non_ascii(
    tmp_path, payload
):
    launcher = tmp_path / build_release.WINDOWS_LAUNCHER_NAME
    launcher.write_bytes(payload)
    with pytest.raises(RuntimeError):
        build_release.validate_windows_launcher(launcher)


def test_windows_launcher_source_is_crlf_and_gitattributes_preserves_it():
    attributes = (PROJECT_ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.bat text eol=crlf" in attributes.splitlines()
    build_release.validate_windows_launcher(
        PROJECT_ROOT / build_release.WINDOWS_LAUNCHER_NAME
    )


def test_windows_launcher_is_ascii_thin_wrapper():
    payload = (PROJECT_ROOT / build_release.WINDOWS_LAUNCHER_NAME).read_bytes()

    assert not payload.startswith(b"\xef\xbb\xbf")
    assert payload.isascii()
    assert payload.endswith(b"\r\n")
    assert b"\r" not in payload.replace(b"\r\n", b"")
    assert b"\n" not in payload.replace(b"\r\n", b"")
    assert b"-B -m scripts.windows_launcher" in payload


def test_windows_launcher_helper_exists_and_imports():
    helper = PROJECT_ROOT / "scripts" / "windows_launcher.py"
    assert helper.is_file()

    result = subprocess.run(
        [sys.executable, "-B", "-c", "import scripts.windows_launcher"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_paper_helper_direct_import_is_safe_with_legacy_windows_stdio():
    # Release-guard CI deliberately installs only pytest, so stub the imported
    # application dependencies and isolate this check to module-level output.
    code = """
import sys
import types
from pathlib import Path

import mathbank

sys.stdout.reconfigure(encoding="cp936", errors="strict")
sys.stderr.reconfigure(encoding="cp936", errors="strict")

dummy = type("Dummy", (), {})
orm = types.ModuleType("sqlalchemy.orm")
orm.Session = dummy
sqlalchemy = types.ModuleType("sqlalchemy")
sqlalchemy.orm = orm
sys.modules["sqlalchemy"] = sqlalchemy
sys.modules["sqlalchemy.orm"] = orm

database = types.ModuleType("mathbank.database")
for name in ("Question", "Paper", "PaperQuestion", "QuestionCurriculum"):
    setattr(database, name, dummy)
sys.modules["mathbank.database"] = database

paths = types.ModuleType("mathbank.paths")
paths.TEMPLATES_DIR = Path(".")
paths.PROJECT_ROOT = Path(".")
paths.EXPORT_PREFLIGHTS_DIR = Path(".system_generated/export_preflights")
paths.LOCAL_CONTENT_SOURCES_PATH = Path(".system_generated/content_sources.local.json")
sys.modules["mathbank.paths"] = paths

diagnostics = types.ModuleType("mathbank.latex_diagnostics")
diagnostics.build_local_latex_diagnostic = lambda *_args, **_kwargs: {}
diagnostics.extract_missing_glyphs = lambda *_args, **_kwargs: []
diagnostics.first_latex_error_offset = lambda *_args, **_kwargs: None
sys.modules["mathbank.latex_diagnostics"] = diagnostics

security = types.ModuleType("mathbank.asset_security")
security.AssetSecurityError = RuntimeError
security.SAFE_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})
security.resolve_upload_asset = lambda *_args, **_kwargs: None
sys.modules["mathbank.asset_security"] = security

# The import-only CI environment has no image decoders or XML libraries.
figures = types.ModuleType("mathbank.vector_figures")
figures.latex_figures = dummy
sys.modules["mathbank.vector_figures"] = figures

import mathbank.paper_helper
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode("cp936", errors="replace")
    assert result.stdout == b""


def _fake_link_files(root, platform_name):
    from mathbank import mobile_components as mobile

    for target in mobile.TARGETS[platform_name]:
        folder = root / mobile.BUNDLE_PREFIX / target
        folder.mkdir(parents=True)
        header = {
            "windows-x64": b"MZ" + bytes(58) + b"\x40\0\0\0PE\0\0\x64\x86",
            "macos-arm64": bytes.fromhex("cffaedfe0c000001"),
            "macos-x86_64": bytes.fromhex("cffaedfe07000001"),
        }[target]
        binary = folder / mobile.binary_name(target)
        binary.write_bytes(header + bytes(1 << 20))
        binary.chmod(0o755)
        (folder / mobile.NOTICES).write_bytes(b"fixture")
        (folder / mobile.MANIFEST).write_text(json.dumps({
            "target": target, "protocol": mobile.PROTOCOL, "sha256": build_release.sha256_file(binary),
            "notices": build_release.sha256_file(folder / mobile.NOTICES),
        }), encoding="ascii")


def _make_minimal_windows_tree(root, *, include_launcher_helper=True):
    _fake_link_files(root, "windows-x64")
    for relative_path in (
        "main.py",
        "requirements.txt",
        "覆盖升级说明.txt",
        "mathbank/__init__.py",
        "scripts/release_overlay.py",
        "scripts/local_launcher.py",
        "static/index.html",
        "static/uploads/.gitkeep",
        "python/python.exe",
        "python/_sqlite3.pyd",
        *(f"python/{name}" for name in build_release.MSVC_RUNTIME_DLLS),
        f"python/{build_release.MSVC_RUNTIME_NOTICE_NAME}",
    ):
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"pass\n")
    (root / build_release.WINDOWS_LAUNCHER_NAME).write_bytes(
        b"@echo off\r\nexit /b 0\r\n"
    )
    if include_launcher_helper:
        (root / build_release.WINDOWS_LAUNCHER_HELPER).write_bytes(b"pass\n")


def test_finished_windows_archive_revalidates_crlf_launcher(tmp_path):
    staging = tmp_path / "staging"
    _make_minimal_windows_tree(staging)

    archive_path = build_release._build_archive(
        staging,
        str(tmp_path / "MathBank-Windows-x64"),
        "windows-x64",
        build_release.WINDOWS_LAUNCHER_NAME,
    )

    with zipfile.ZipFile(archive_path, "r") as archive:
        payload = archive.read(build_release.WINDOWS_LAUNCHER_NAME)
        manifest = json.loads(archive.read("RELEASE-MANIFEST.json"))
    assert payload == b"@echo off\r\nexit /b 0\r\n"
    assert build_release.WINDOWS_LAUNCHER_HELPER in {
        entry["path"] for entry in manifest["files"]
    }
    assert build_release.WINDOWS_LAUNCHER_HELPER in archive.namelist()


def test_windows_release_tree_requires_app_local_msvc_runtime(tmp_path):
    _make_minimal_windows_tree(tmp_path)
    (tmp_path / "python" / "msvcp140.dll").unlink()

    with pytest.raises(RuntimeError, match="msvcp140.dll"):
        build_release.assert_release_tree_clean(tmp_path, "windows-x64")


def test_windows_release_tree_requires_launcher_helper(tmp_path):
    _make_minimal_windows_tree(tmp_path, include_launcher_helper=False)

    with pytest.raises(RuntimeError, match="scripts/windows_launcher.py"):
        build_release.assert_release_tree_clean(tmp_path, "windows-x64")


def _make_minimal_macos_tree(root):
    _fake_link_files(root, "macos")
    for relative_path in (
        "main.py",
        "requirements.txt",
        "覆盖升级说明.txt",
        "mathbank/__init__.py",
        "scripts/release_overlay.py",
        "scripts/local_launcher.py",
        "static/index.html",
        "static/uploads/.gitkeep",
        "启动题库系统.command",
    ):
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("safe\n", encoding="utf-8")
    (root / "启动题库系统.command").chmod(0o755)


def test_release_copy_excludes_internal_tools_and_preserves_runtime_imports(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    staged = tmp_path / "staged"
    for relative_path in (
        *build_release.ROOT_FILE_ALLOWLIST,
        "启动题库系统.command",
        "scripts/__init__.py",
        "scripts/backup.py",
        "scripts/restore.py",
        "scripts/search_questions.py",
        "mathbank/backup.py",
        "mathbank/db_migrations.py",
        "mathbank/database.py",
        "mathbank/sync_helper.py",
        "mathbank/ocr_illustrations.py",
        "mathbank/ocr_figure_review.py",
        "mathbank/ocr_raster_layout.py",
        *INTERNAL_TOOL_MODULE_PATHS,
        *NON_RUNTIME_RELEASE_SCRIPT_PATHS,
        "scripts/resources/classification_proposal.schema.json",
        "scripts/resources/classification_proposal.example.json",
        "scripts/resources/nested/protocol.json",
        "MathBank/Knowledge_Backfill.py",
        "Scripts/Resources/protocol.json",
        # These names belong to other package paths and must survive.
        "mathbank/resources/classification_proposal.example.json",
        "mathbank/vendor/knowledge_backfill.py",
        "mathbank/vendor/difficulty_batch.py",
        "scripts/vendor/question_exchange.py",
        "scripts/vendor/difficulty_classify.py",
        "scripts/vendor/backfill_question_references.py",
        "mathbank/vendor/zhixue_archive_conversion.py",
        "scripts/vendor/zhixue_formula_check.js",
        "templates/template.tex",
    ):
        path = source / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"pass\n")
    for relative_name in build_release.STATIC_ALLOWLIST:
        path = source / "static" / relative_name
        if relative_name in {"css", "js", "lib"}:
            path.mkdir(parents=True, exist_ok=True)
            (path / "runtime.txt").write_bytes(b"runtime asset\n")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"runtime asset\n")

    safe_modules = (
        "mathbank.paths",
        # A release branch may precede the optional product module. Test it
        # only when this branch contains it; never borrow uncommitted sources.
        *(("mathbank.sub_knowledge",) if (PROJECT_ROOT / "mathbank/sub_knowledge.py").is_file() else ()),
        "mathbank.question_assets",
        "mathbank.curriculums",
        "mathbank.server_config",
        "mathbank.storage_access",
        "scripts.local_launcher",
        "scripts.serve",
        "scripts.windows_launcher",
        "scripts.release_overlay",
    )
    # Real, standard-library-only runtime sources make the import smoke useful
    # even in the release-guard CI job, which installs only pytest.
    for relative_path in (
        "mathbank/__init__.py",
        *(name.replace(".", "/") + ".py" for name in safe_modules),
    ):
        path = source / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PROJECT_ROOT / relative_path, path)
    curriculum = {"必修一": {"1. 集合": ["1.1 集合的概念"]}}
    for version in ("A", "B", "S", "H"):
        path = source / "mathbank/resources/curriculums" / f"{version}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(curriculum, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(build_release, "BASE_DIR", str(source))
    build_release.copy_app_files(staged, "启动题库系统.command")

    for relative_path in (*INTERNAL_TOOL_MODULE_PATHS, *NON_RUNTIME_RELEASE_SCRIPT_PATHS):
        assert not (staged / relative_path).exists(), relative_path
    assert not (staged / "scripts/resources").exists()
    # Case-insensitive source files may alias these paths on macOS/Windows.
    assert not (staged / "MathBank/Knowledge_Backfill.py").exists()
    assert not (staged / "Scripts/Resources").exists()
    for relative_path in (
        "main.py",
        "scripts/backup.py",
        "scripts/restore.py",
        "scripts/search_questions.py",
        "mathbank/backup.py",
        "mathbank/db_migrations.py",
        "mathbank/database.py",
        "mathbank/sync_helper.py",
        "mathbank/ocr_illustrations.py",
        "mathbank/ocr_figure_review.py",
        "mathbank/ocr_raster_layout.py",
        "mathbank/resources/classification_proposal.example.json",
        "mathbank/vendor/knowledge_backfill.py",
        "mathbank/vendor/difficulty_batch.py",
        "scripts/vendor/question_exchange.py",
        "scripts/vendor/difficulty_classify.py",
        "scripts/vendor/backfill_question_references.py",
        "mathbank/vendor/zhixue_archive_conversion.py",
        "scripts/vendor/zhixue_formula_check.js",
        "templates/template.tex",
        *("mathbank/resources/curriculums/" + version + ".json" for version in ("A", "B", "S", "H")),
        *(name.replace(".", "/") + ".py" for name in safe_modules),
    ):
        assert (staged / relative_path).read_bytes() == (source / relative_path).read_bytes()
    assert build_release._release_path_violation(
        "python/site-packages/vendor/knowledge_backfill.py"
    ) is None
    assert build_release._release_path_violation(
        "python/site-packages/scripts/resources/protocol.json"
    ) is None
    assert build_release._release_path_violation(
        "python/site-packages/vendor/difficulty_batch.py"
    ) is None
    assert build_release._release_path_violation(
        "python/site-packages/vendor/difficulty_classify.py"
    ) is None
    assert build_release._release_path_violation(
        "python/site-packages/vendor/backfill_question_references.py"
    ) is None

    smoke_code = """
import importlib
from pathlib import Path
import sys
root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
for name in sys.argv[2:]:
    module = importlib.import_module(name)
    assert Path(module.__file__).resolve().is_relative_to(root), name
from mathbank.curriculums import load_curriculum
assert load_curriculum("A")["必修一"]["1. 集合"] == ["1.1 集合的概念"]
"""
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-c", smoke_code, str(staged), *safe_modules],
        cwd=staged,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert not list(staged.rglob("__pycache__"))


def test_git_ignores_only_local_batch_tools_and_their_dedicated_tests(tmp_path):
    shutil.copy2(PROJECT_ROOT / ".gitignore", tmp_path / ".gitignore")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    ignored_paths = [
        *INTERNAL_TOOL_MODULE_PATHS,
        "scripts/migrate_word_math_private_chars.py",
        "tests/test_migrate_word_math_private_chars.py",
        "tests/test_backfill_question_references.py",
        "tests/test_question_references_exchange.py",
        "scripts/resources/classification_proposal.schema.json",
        "scripts/resources/classification_proposal.example.json",
        *("tests/test_" + name + ".py" for name in (
            "association_batch", "classification_proposals", "knowledge_backfill",
            "knowledge_backfill_apply", "question_exchange", "difficulty_batch",
        )),
    ]
    runtime_paths = [
        "mathbank/sub_knowledge.py", "mathbank/ocr_illustrations.py",
        "mathbank/ocr_figure_review.py", "mathbank/ocr_raster_layout.py",
        "mathbank/resources/curriculums/A.json", "scripts/build_release.py",
        "scripts/local_launcher.py", "scripts/backup.py", "scripts/restore.py",
        "tests/test_release_hardening.py", "tests/test_sub_knowledge.py",
        "tests/test_single_ocr_illustrations.py",
        "mathbank/vendor/difficulty_batch.py", "scripts/vendor/difficulty_classify.py",
        "scripts/vendor/backfill_question_references.py", "mathbank/question_references.py",
        "tests/test_question_references.py", "tests/test_question_references_api.py",
    ]
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "-z", "--stdin"],
        input=("\0".join(ignored_paths + runtime_paths) + "\0").encode("utf-8"),
        cwd=tmp_path, capture_output=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert set(result.stdout.decode("utf-8").rstrip("\0").split("\0")) == set(ignored_paths)


@pytest.mark.parametrize("forbidden_path", INTERNAL_TOOL_FORBIDDEN_MEMBERS)
def test_release_tree_rejects_internal_tool_files_and_directories(
    tmp_path, forbidden_path
):
    _make_minimal_macos_tree(tmp_path)
    path = tmp_path / forbidden_path
    if forbidden_path.endswith("/"):
        path.mkdir(parents=True, exist_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"must not ship\n")
    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.assert_release_tree_clean(tmp_path, "macos")


@pytest.mark.parametrize(
    "forbidden_path",
    [
        "static/.DS_Store",
        "static/test_uploads/capture.png",
        "docs/pdf-layout-upgrade.md",
        "tests/test_release.py",
        "tests/artifacts/capture.png",
        ".pytest_cache/v/cache/nodeids",
        "mathbank/__pycache__/module.pyc",
        ".env",
        "math_question_bank.db",
        "data_backup/custom_metadata.json",
        ".system_generated/local_token",
        "static/uploads/user.png",
        "venv/bin/python",
    ],
)
def test_release_tree_rejects_hidden_test_and_data_artifacts(tmp_path, forbidden_path):
    _make_minimal_macos_tree(tmp_path)
    path = tmp_path / forbidden_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"must not ship")
    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.assert_release_tree_clean(tmp_path, "macos")


def test_release_manifest_records_every_staged_file_hash(tmp_path):
    _make_minimal_macos_tree(tmp_path)
    build_release.assert_release_tree_clean(tmp_path, "macos")
    manifest_path = build_release.write_release_manifest(tmp_path, "macos")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = {entry["path"]: entry for entry in manifest["files"]}
    assert manifest["app_version"] == build_release.__version__
    assert manifest["platform"] == "macos"
    assert manifest["overlay"] == {
        "managed_roots": build_release._overlay_managed_roots("macos"),
        "protected_paths": list(build_release.OVERLAY_PROTECTED_PATHS),
        "schema_version": 1,
    }
    assert "RELEASE-MANIFEST.json" not in entries
    assert entries["main.py"]["sha256"] == build_release.sha256_file(
        tmp_path / "main.py"
    )
    assert entries["main.py"]["size"] == (tmp_path / "main.py").stat().st_size
    assert release_overlay.apply_release_overlay(tmp_path, "macos")["status"] == "updated"


def test_reviewed_certifi_tests_are_pruned_before_strict_release_check(tmp_path):
    _make_minimal_macos_tree(tmp_path)
    certifi_tests = tmp_path / "python" / "site-packages" / "certifi" / "tests"
    certifi_tests.mkdir(parents=True)
    (certifi_tests / "test_certify.py").write_text("assert True\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.assert_release_tree_clean(tmp_path, "macos")

    build_release._prune_dependency_test_artifacts(
        tmp_path / "python" / "site-packages"
    )
    build_release.assert_release_tree_clean(tmp_path, "macos")
    assert not certifi_tests.exists()


def test_reviewed_dependency_non_runtime_payloads_are_pruned(tmp_path):
    _make_minimal_macos_tree(tmp_path)
    site_packages = tmp_path / "python" / "site-packages"
    payloads = (
        site_packages / "colorama" / "tests",
        site_packages / "fastapi" / ".agents",
        site_packages / "greenlet" / "tests",
    )
    for payload in payloads:
        payload.mkdir(parents=True)
        (payload / "fixture.txt").write_text("non-runtime\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.assert_release_tree_clean(tmp_path, "macos")

    build_release._prune_dependency_test_artifacts(site_packages)
    build_release.assert_release_tree_clean(tmp_path, "macos")
    assert all(not payload.exists() for payload in payloads)


def test_docx_relationship_metadata_is_allowed(tmp_path):
    _make_minimal_macos_tree(tmp_path)
    relationship_file = (
        tmp_path
        / "python"
        / "site-packages"
        / "docx"
        / "templates"
        / "default-docx-template"
        / "_rels"
        / ".rels"
    )
    relationship_file.parent.mkdir(parents=True)
    relationship_file.write_text("relationships\n", encoding="utf-8")
    build_release.assert_release_tree_clean(tmp_path, "macos")


def _build_macos_fixture(staging, tmp_path):
    """Windows cannot represent Unix execute bits in files made by chmod."""
    from mathbank import mobile_components as mobile

    executables = {"启动题库系统.command"} | {
        f"{mobile.BUNDLE_PREFIX}/{target}/{mobile.binary_name(target)}"
        for target in mobile.TARGETS["macos"]
    }
    from_file = zipfile.ZipInfo.from_file

    def fixture_info(*args, **kwargs):
        info = from_file(*args, **kwargs)
        if info.create_system == 0 and info.filename in executables:
            info.create_system = 3
            info.external_attr = 0o100755 << 16
        return info

    # Only synthesize the Mac fixture's metadata. Keep production validation
    # intact on every host, including the negative tests below.
    with pytest.MonkeyPatch.context() as patch:
        if sys.platform == "win32":
            patch.setattr(zipfile.ZipInfo, "from_file", staticmethod(fixture_info))
        return build_release._build_archive(
            staging,
            str(tmp_path / "MathBank-macOS"),
            "macos",
            "启动题库系统.command",
        )


def test_finished_archive_crc_manifest_and_sidecar(tmp_path):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_path = _build_macos_fixture(staging, tmp_path)
    checksum_path = Path(archive_path + ".sha256")
    assert checksum_path.is_file()
    assert checksum_path.read_text(encoding="utf-8").split()[0] == build_release.sha256_file(
        archive_path
    )
    with zipfile.ZipFile(archive_path, "r") as archive:
        names = {info.filename.rstrip("/") for info in archive.infolist()}
        launcher = archive.getinfo("启动题库系统.command")
    assert {"main.py", "覆盖升级说明.txt", "RELEASE-MANIFEST.json"}.issubset(names)
    assert not any(name.startswith("MathBank-") for name in names)
    assert launcher.create_system == 3
    assert launcher.external_attr >> 16 & 0o111


@pytest.mark.parametrize(
    "forbidden_path",
    [
        "docs/community-qa.md",
        "tests/fixtures/school_math_symbols.json",
        "tests/artifacts/capture.png",
        ".pytest_cache/v/cache/nodeids",
    ],
)
def test_finished_archive_rejects_documentation_and_test_artifacts(
    tmp_path, forbidden_path
):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_path = _build_macos_fixture(staging, tmp_path)
    with zipfile.ZipFile(archive_path, "a") as archive:
        archive.writestr(forbidden_path, b"must not ship")

    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.verify_zip_archive(
            archive_path,
            {"RELEASE-MANIFEST.json", "main.py", "启动题库系统.command"},
        )


@pytest.mark.parametrize("forbidden_path", INTERNAL_TOOL_FORBIDDEN_MEMBERS)
def test_finished_archive_rejects_internal_tool_files_and_directories(
    tmp_path, forbidden_path
):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_path = _build_macos_fixture(staging, tmp_path)
    with zipfile.ZipFile(archive_path, "a") as archive:
        archive.writestr(forbidden_path, b"" if forbidden_path.endswith("/") else b"must not ship\n")
    # A CRC-valid, otherwise well-formed archive must fail the explicit package
    # boundary before the manifest's extra-member check can catch it.
    with pytest.raises(RuntimeError, match="forbidden artifacts"):
        build_release.verify_zip_archive(
            archive_path,
            {"RELEASE-MANIFEST.json", "main.py", "启动题库系统.command"},
        )


def test_failed_final_verification_removes_archive_and_checksum(
    tmp_path, monkeypatch
):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_stem = tmp_path / "MathBank-macOS"
    checksum = tmp_path / "MathBank-macOS.zip.sha256"
    checksum.write_text("stale\n", encoding="utf-8")
    monkeypatch.setattr(
        build_release,
        "verify_zip_archive",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("injected")),
    )

    with pytest.raises(RuntimeError, match="injected"):
        build_release._build_archive(
            staging,
            str(archive_stem),
            "macos",
            "启动题库系统.command",
        )

    assert not archive_stem.with_suffix(".zip").exists()
    assert not checksum.exists()


def test_failed_release_preflight_also_removes_stale_outputs(tmp_path):
    staging = tmp_path / "invalid-staging"
    staging.mkdir()
    archive_stem = tmp_path / "MathBank-macOS"
    archive = archive_stem.with_suffix(".zip")
    checksum = tmp_path / "MathBank-macOS.zip.sha256"
    archive.write_bytes(b"stale")
    checksum.write_text("stale\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="missing required files"):
        build_release._build_archive(
            staging,
            str(archive_stem),
            "macos",
            "启动题库系统.command",
        )

    assert not archive.exists()
    assert not checksum.exists()


def test_main_failure_removes_stale_and_partial_cross_platform_outputs(
    tmp_path, monkeypatch
):
    dist = tmp_path / "dist"
    dist.mkdir()
    unrelated = dist / "teacher-notes.txt"
    unrelated.write_text("keep", encoding="utf-8")
    monkeypatch.setattr(build_release, "DIST_DIR", str(dist))

    def write_windows_output():
        (dist / "MathBank-Windows-x64.zip").write_bytes(b"partial")
        (dist / "MathBank-Windows-x64.zip.sha256").write_text(
            "partial\n", encoding="utf-8"
        )

    for function_name in (
        "validate_target_requirements",
        "clean_directories",
        "download_python",
        "download_and_extract_sqlite",
        "download_and_extract_msvc_runtime",
        "configure_python_path",
        "download_and_extract_wheels",
        "copy_app_files",
        "create_launcher",
    ):
        monkeypatch.setattr(build_release, function_name, lambda *_args: None)
    monkeypatch.setattr(build_release, "validate_release_source", lambda: None)
    monkeypatch.setattr(build_release, "zip_release", write_windows_output)
    monkeypatch.setattr(
        build_release,
        "zip_macos_release",
        lambda: (_ for _ in ()).throw(RuntimeError("macOS injected failure")),
    )

    with pytest.raises(RuntimeError, match="macOS injected failure"):
        build_release.main()

    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert not any((dist / name).exists() for name in build_release.RELEASE_OUTPUT_NAMES)

    for name in build_release.RELEASE_OUTPUT_NAMES:
        (dist / name).write_text("stale", encoding="utf-8")
    monkeypatch.setattr(
        build_release,
        "validate_release_source",
        lambda: (_ for _ in ()).throw(RuntimeError("preflight injected failure")),
    )
    with pytest.raises(RuntimeError, match="preflight injected failure"):
        build_release.main()
    assert not any((dist / name).exists() for name in build_release.RELEASE_OUTPUT_NAMES)
    assert unrelated.read_text(encoding="utf-8") == "keep"


def test_clean_directories_preserves_unrelated_dist_artifacts(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    unrelated = dist / "teacher-notes.txt"
    unrelated.parent.mkdir()
    unrelated.write_text("keep", encoding="utf-8")
    build_dir = dist / "mathbank-windows"
    wheels_dir = dist / "wheels"
    macos_dir = dist / "mathbank-macos"
    for directory in (build_dir, wheels_dir, macos_dir):
        directory.mkdir()
        (directory / "old").write_text("remove", encoding="utf-8")
    (dist / "MathBank-macOS.zip").write_bytes(b"old")

    monkeypatch.setattr(build_release, "DIST_DIR", str(dist))
    monkeypatch.setattr(build_release, "BUILD_DIR", str(build_dir))
    monkeypatch.setattr(build_release, "WHEELS_DIR", str(wheels_dir))
    monkeypatch.setattr(build_release, "MACOS_BUILD_DIR", str(macos_dir))
    monkeypatch.setattr(build_release, "PYTHON_DIR", str(build_dir / "python"))
    monkeypatch.setattr(
        build_release,
        "SITE_PACKAGES",
        str(build_dir / "python" / "site-packages"),
    )

    build_release.clean_directories()

    assert unrelated.read_text(encoding="utf-8") == "keep"
    assert not (dist / "MathBank-macOS.zip").exists()
    assert (build_dir / "python" / "site-packages").is_dir()


def test_finished_archive_rejects_crc_valid_member_tampering(tmp_path):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_path = Path(_build_macos_fixture(staging, tmp_path))
    rewritten = tmp_path / "tampered.zip"
    with zipfile.ZipFile(archive_path, "r") as source, zipfile.ZipFile(
        rewritten, "w", compression=zipfile.ZIP_DEFLATED
    ) as target:
        for info in source.infolist():
            payload = source.read(info.filename)
            if info.filename == "main.py":
                assert payload
                payload = b"x" * len(payload)
            target.writestr(info, payload)

    # Rewriting updates the CRC, so only the embedded SHA-256 manifest can
    # detect this kind of valid-ZIP tampering.
    build_release.validate_zip(rewritten, "tampered release")
    with pytest.raises(RuntimeError, match="SHA-256 does not match manifest"):
        build_release.verify_zip_archive(
            rewritten,
            {"RELEASE-MANIFEST.json", "main.py", "启动题库系统.command"},
        )


@pytest.mark.parametrize(
    "member,reason",
    [
        ("启动题库系统.command", "launcher is not executable"),
        ("mathbank/resources/mobile-link/macos-arm64/MathBankPrivateNode", "component is not executable"),
        ("mathbank/resources/mobile-link/macos-x86_64/MathBankPrivateNode", "component is not executable"),
    ],
)
def test_finished_macos_archive_rejects_non_executable_member(tmp_path, member, reason):
    staging = tmp_path / "staging"
    _make_minimal_macos_tree(staging)
    archive_path = Path(_build_macos_fixture(staging, tmp_path))
    rewritten = tmp_path / "non-executable.zip"
    with zipfile.ZipFile(archive_path, "r") as source, zipfile.ZipFile(
        rewritten, "w", compression=zipfile.ZIP_DEFLATED
    ) as target:
        for source_info in source.infolist():
            info = zipfile.ZipInfo(source_info.filename, source_info.date_time)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = source_info.create_system
            info.external_attr = source_info.external_attr
            if info.filename == member:
                info.create_system = 3
                info.external_attr = 0o100644 << 16
            target.writestr(info, source.read(source_info.filename))

    with pytest.raises(RuntimeError, match=reason):
        build_release.verify_zip_archive(
            rewritten,
            {"RELEASE-MANIFEST.json", "main.py", "启动题库系统.command"},
        )


def test_static_release_allowlist_excludes_uploads_and_test_assets():
    assert "js" in build_release.STATIC_ALLOWLIST
    assert "test_uploads" not in build_release.STATIC_ALLOWLIST
    assert "uploads" not in build_release.STATIC_ALLOWLIST
    assert build_release._release_path_violation("static/uploads/.gitkeep") is None
    assert build_release._release_path_violation("static/uploads/user.png")
    assert build_release._release_path_violation("data_backup/custom_metadata.json")


def test_launchers_use_shared_environment_and_startup_flow():
    mac = (PROJECT_ROOT / "启动题库系统.command").read_text(encoding="utf-8")
    windows = (PROJECT_ROOT / "启动题库系统.bat").read_text(encoding="utf-8")
    shared = (PROJECT_ROOT / "scripts/local_launcher.py").read_text(encoding="utf-8")
    assert "scripts.local_launcher" in mac
    assert "scripts.windows_launcher" in windows
    assert "sys.version_info < (3, 10)" in shared
    assert "--check-mac-venv" in mac and "--check-mac-venv" in shared
    assert "python-build-standalone/releases/download" in mac
    assert "find_supported_python" in mac
    assert "MATHBANK_NO_PAUSE" in windows
    assert "MATHBANK_NO_PAUSE" in mac
    assert "from mathbank.paths import PROJECT_ROOT" in shared
    assert "ProxyHandler({})" in shared
    assert "MATHBANK_LAUNCH_ID" in shared
    for source in (mac, windows, shared):
        assert "--reload" not in source
        assert "taskkill" not in source.lower()
        assert "Get-CimInstance" not in source
        assert "scripts.release_overlay" not in source
    assert "creation_ticks" not in shared
    assert "requirements.sha256" in shared
    assert "pymupdf as fitz" in shared


def test_release_builder_uses_invoking_interpreter_for_pip():
    source = (PROJECT_ROOT / "scripts" / "build_release.py").read_text(
        encoding="utf-8"
    )
    assert 'sys.executable,\n        "-m",\n        "pip"' in source
    assert '"pip", "download"' not in source


def test_windows_ci_builds_and_import_smokes_embedded_runtime():
    workflow = (PROJECT_ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    assert "download_and_extract_msvc_runtime()" in workflow
    assert "validate_windows_runtime(b.BUILD_DIR)" in workflow
    assert "b.zip_release()" in workflow
    assert "invalid old state" in workflow
    assert "Start and reopen the packaged Windows service" in workflow
    assert "server_instance_id" in workflow
    assert "X-MathBank-Launch-ID" in workflow
    assert "tests/test_windows_launcher.py" in workflow


def test_release_builder_never_runs_during_unit_import(monkeypatch):
    # Importing the module above must be side-effect free; guard against a
    # future unconditional main() call without executing a real build here.
    monkeypatch.setattr(build_release, "clean_directories", lambda: pytest.fail("built"))
    assert callable(build_release.main)
    assert shutil.which("definitely-not-a-command") is None


@pytest.mark.parametrize("filename,old,new", [
    ("requirements-windows.txt", "pillow==12.3.0", 'pillow==12.3.0; python_version < "3.11"'),
    ("requirements-windows.txt", "pillow==12.3.0", "pillow==13.0.0"),
    ("requirements-windows.txt", "colorama==0.4.6", "colorama==0.4.5"),
    ("requirements-windows.txt", "pillow==12.3.0", "-r requirements.txt"),
    ("requirements-windows.txt", "pillow==12.3.0", "pillow==12.3.0\npillow==12.3.0"),
    ("requirements-windows.txt", "pillow==12.3.0", "pillow==12.3.0\nPillow==12.3.0"),
    ("requirements.txt", 'pillow==13.0.0; python_version >= "3.11"', "pillow==13.0.0"),
    ("requirements.txt", "colorama==0.4.6", 'colorama==0.4.6; sys_platform == "win32"'),
    ("requirements.txt", "colorama==0.4.6", "colorama==0.4.6\ncolorama==0.4.6"),
])
def test_target_requirements_fail_closed_on_markers_includes_duplicates_or_drift(tmp_path, monkeypatch, filename, old, new):
    for name in ("requirements.txt", "requirements-windows.txt"):
        (tmp_path / name).write_text((PROJECT_ROOT / name).read_text(encoding="utf-8"), encoding="utf-8")
    path = tmp_path / filename
    source = path.read_text(encoding="utf-8")
    assert old in source
    path.write_text(source.replace(old, new), encoding="utf-8")
    monkeypatch.setattr(build_release, "BASE_DIR", str(tmp_path))
    with pytest.raises(RuntimeError):
        build_release.validate_target_requirements()


@pytest.mark.parametrize("platform_name", ["windows-x64", "macos"])
def test_link_worker_is_required_checked_and_limited_to_selected_platform(tmp_path, platform_name):
    from mathbank import mobile_components as mobile

    make_tree = _make_minimal_macos_tree if platform_name == "macos" else _make_minimal_windows_tree
    make_tree(tmp_path)
    build_release.assert_release_tree_clean(tmp_path, platform_name)
    folder = tmp_path / mobile.BUNDLE_PREFIX
    target = mobile.TARGETS[platform_name][0]
    entry = folder / target / mobile.binary_name(target)
    for name in ("paired-devices.json", "lan-mac.json", "MathBank-Link.apk", "private-node/tailscaled.state",
                 "mathbankprivatenode.exe.alt", "other-platform/MathBankPrivateNode"):
        unexpected = folder / name
        unexpected.parent.mkdir(exist_ok=True)
        unexpected.write_bytes(b"private fixture")
        with pytest.raises(RuntimeError, match="MathBank Link"):
            build_release.assert_release_tree_clean(tmp_path, platform_name)
        unexpected.unlink()
        if unexpected.parent != folder:
            unexpected.parent.rmdir()
    with entry.open("ab") as f:
        f.write(b"tampered")
    with pytest.raises(RuntimeError, match="MathBank Link"):
        build_release.assert_release_tree_clean(tmp_path, platform_name)
    entry.unlink()
    with pytest.raises(RuntimeError, match="MathBank Link"):
        build_release.assert_release_tree_clean(tmp_path, platform_name)


@pytest.mark.parametrize("member", ["mobile-link/build/phone/MathBank-Link.apk", "MOBILE-LINK/private-node/",
                                     "mathbank/resources/mobile-link/windows-x64/MathBankPrivateNode.exe",
                                     "mathbank/resources/mobile-link/macos-arm64/paired-devices.json",
                                     "mathbank/resources/mobile-link/macos-arm64/private-node/"])
def test_archive_blocks_phone_profile_and_wrong_worker(tmp_path, member):
    staged = tmp_path / "state"
    _make_minimal_macos_tree(staged)
    path = _build_macos_fixture(staged, tmp_path)
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr(member, b"" if member.endswith("/") else b"extra")
    with pytest.raises(RuntimeError, match="MathBank Link|forbidden artifacts"):
        build_release.verify_zip_archive(path, {"main.py"})

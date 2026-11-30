"""Portable discovery, exact compiler invocation and native deployment checks."""
import os
from pathlib import Path
import subprocess
import sys

import pytest

from mathbank import tex_runtime as tex


def fake_binary(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"test executable")
    path.chmod(0o755)
    return path


def test_explicit_compiler_wins_and_invalid_path_does_not_silently_fall_back(tmp_path):
    engine = fake_binary(tmp_path / "TeX Live 空格" / ("xelatex.exe" if os.name == "nt" else "xelatex"))
    env = {"MATHBANK_XELATEX_PATH": str(engine), "MATHBANK_TEXLIVE_BIN": "missing"}
    assert tex.find_xelatex(env) == str(engine)
    env["MATHBANK_XELATEX_PATH"] = str(tmp_path / "missing-engine")
    with pytest.raises(ValueError, match="MATHBANK_XELATEX_PATH"):
        tex.find_xelatex(env)


def test_configured_bin_keeps_xelatex_name_and_sibling_tool_path(tmp_path, monkeypatch):
    engine = fake_binary(tmp_path / ("xelatex.exe" if os.name == "nt" else "xelatex"))
    monkeypatch.delenv("MATHBANK_XELATEX_PATH", raising=False)
    monkeypatch.setenv("MATHBANK_TEXLIVE_BIN", str(tmp_path))
    original = os.environ.get("PATH")
    assert tex.find_xelatex() == str(engine)
    environment = tex.build_restricted_tex_environment(tmp_path / "work")
    assert environment["PATH"].split(os.pathsep)[0] == str(tmp_path)
    assert os.environ.get("PATH") == original
    assert environment["openin_any"] == environment["openout_any"] == "p"
    assert environment["shell_escape"] == "0"
    assert environment["TEXMFOUTPUT"] == str(tmp_path / "work")


def test_mactex_fallback_does_not_change_global_environment(monkeypatch):
    monkeypatch.setattr(tex.platform, "system", lambda: "Darwin")
    calls = []
    def which(name, *, path=None):
        calls.append(path)
        return "/Library/TeX/texbin/xelatex" if path == "/Library/TeX/texbin" else None
    monkeypatch.setattr(tex.shutil, "which", which)
    assert tex.find_xelatex({"PATH": "/empty"}) == "/Library/TeX/texbin/xelatex"
    assert calls == ["/empty", "/Library/TeX/texbin"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX TeX Live executable symlinks")
def test_xelatex_symlink_does_not_turn_into_plain_xetex(tmp_path):
    target = fake_binary(tmp_path / "xetex")
    link = tmp_path / "xelatex"
    link.symlink_to(target)
    assert tex.find_xelatex({"MATHBANK_XELATEX_PATH": str(link)}) == str(link)


def test_template_and_engine_changes_invalidate_runtime_signature(tmp_path, monkeypatch):
    engine = fake_binary(tmp_path / "xelatex")
    monkeypatch.setattr(tex, "find_xelatex", lambda: str(engine))
    baseline = tex.tex_runtime_signature()
    engine.write_bytes(b"updated compiler")
    assert tex.tex_runtime_signature() != baseline
    template = tmp_path / "templates/exam-zh"
    template.mkdir(parents=True)
    (template / "exam-zh.cls").write_text("class version 1")
    monkeypatch.setattr(tex, "TEMPLATES_DIR", tmp_path / "templates")
    before = tex.tex_runtime_signature()
    (template / "exam-zh.cls").write_text("class version 2, changed")
    assert tex.tex_runtime_signature() != before


def test_stage_bundled_templates_avoids_host_examzh_version(tmp_path):
    tex.stage_exam_templates(tmp_path)
    source = tex.TEMPLATES_DIR / "exam-zh"
    for name in ("exam-zh.cls", "exam-zh-math.sty", "exam-zh-question.sty", "wrapstuff.sty"):
        assert (tmp_path / name).read_bytes() == (source / name).read_bytes()


def test_missing_glyph_cannot_be_delivered_as_tikz_preview(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from mathbank import tikz_render
    monkeypatch.setattr(tikz_render, "find_xelatex", lambda: "xelatex")
    def run(command, *, cwd, **options):
        assert "-no-shell-escape" in command and "-halt-on-error" in command
        assert options["env"]["openin_any"] == "p"
        source = Path(cwd, "figure.tex").read_text(encoding="utf-8")
        assert "fontset=fandol" in source
        Path(cwd, "figure.log").write_text("Missing character: There is no 🦄", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout=b"truncated stdout", stderr=b"")
    monkeypatch.setattr(tikz_render.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="Missing character"):
        tikz_render.compile_tikz_to_png("bad fixture", uploads_dir=tmp_path, url_prefix="static/uploads")
    assert list(tmp_path.iterdir()) == []


def test_word_fallback_uses_same_restrictions_and_full_log(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from mathbank import word_export_helper as word
    monkeypatch.setattr(word, "find_xelatex", lambda: "xelatex")
    def run(command, *, cwd, **options):
        assert "-no-shell-escape" in command
        assert options["env"]["openout_any"] == "p"
        assert "fontset=fandol" in Path(cwd, "formula.tex").read_text(encoding="utf-8")
        Path(cwd, "formula.pdf").write_bytes(b"not deliverable")
        Path(cwd, "formula.log").write_text("Missing character: There is no 🦄", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout=b"truncated stdout")
    monkeypatch.setattr(word.subprocess, "run", run)
    assert word._formula_fallback_png("x") is None


@pytest.mark.skipif(os.getenv("MATHBANK_TEST_TEXLIVE_NATIVE") != "1", reason="opt-in native deployment smoke")
def test_native_deployment_smoke_does_not_initialize_formal_database(tmp_path):
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ, MATHBANK_DATA_DIR=str(tmp_path / "must-not-be-used"))
    process = subprocess.run([sys.executable, "-B", "-m", "scripts.check_tex_runtime", "--require-year", "2026", "--smoke"],
                             cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=240)
    assert process.returncode == 0, process.stdout + process.stderr
    assert '"texlive_year": 2026' in process.stdout
    assert '"tikz_png": true' in process.stdout
    assert not (tmp_path / "must-not-be-used").exists()

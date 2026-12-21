"""Default distribution and machine-local QA opt-out, without a real database."""

import json
from pathlib import Path

import pytest

from mathbank.processing_limits import public_processing_limits
from mathbank.ui_settings import community_qa_enabled, render_qa_visibility


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("value", [None, "1", "true", "yes", "on"])
def test_qa_ships_enabled_by_default(monkeypatch, value):
    monkeypatch.delenv("MATHBANK_QA_ENABLED", raising=False)
    if value is not None:
        monkeypatch.setenv("MATHBANK_QA_ENABLED", value)
    assert community_qa_enabled()


@pytest.mark.parametrize("value", ["0", "FALSE", " no ", "off"])
def test_qa_local_opt_out(monkeypatch, value):
    monkeypatch.setenv("MATHBANK_QA_ENABLED", value)
    assert not community_qa_enabled()


@pytest.mark.parametrize("enabled", [True, False])
def test_index_route_serves_visibility_and_keeps_other_workspaces(monkeypatch, enabled):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from mathbank.workbench_api import create_workbench_router

    monkeypatch.setenv("MATHBANK_QA_ENABLED", "1" if enabled else "0")
    app = FastAPI()
    app.include_router(create_workbench_router(
        local_token="test-token", server_instance_id="test-instance", is_pdf_cloud_only=lambda: True,
        uploads_dir=ROOT / "static" / "test_uploads", upload_url_prefix="static/test_uploads",
    ))
    with TestClient(app) as client:
        response = client.get("/")
    html = response.text
    assert response.status_code == 200
    assert "no-store" in response.headers["Cache-Control"]
    assert f"window.__qaEnabled = {json.dumps(enabled)}" in html
    assert f"window.__processingLimits = {json.dumps(public_processing_limits())}" in html
    for marker in ('id="appNavQa"', 'id="ws-btn-qa"', 'id="qaWorkspaceSection"', '/static/js/qa-data.js', '/static/js/qa.js'):
        assert (marker in html) is enabled
    for workspace in ("dashboard", "bank", "import", "paper", "records"):
        assert f'id="{workspace}WorkspaceSection"' in html
    assert ("qa-disabled" in html) is not enabled
    assert '/static/js/api.js?v=' in html
    assert '/static/js/workspace.js?v=' in html


def test_visibility_does_not_modify_bundled_source():
    html = (ROOT / "static/index.html").read_text(encoding="utf-8")
    assert render_qa_visibility(html, enabled=True) == html
    assert html.count("<!-- QA_START -->") == html.count("<!-- QA_END -->") == 4

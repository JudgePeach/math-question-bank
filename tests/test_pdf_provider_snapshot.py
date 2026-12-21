"""The retained legacy parser honors explicit frozen providers and cache keys.

The default metadata project path is covered by test_pdf_local_draft_http.
"""
from functools import partial
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import pytest

from pdf_feature_contract import experimental_pdf_only
from mathbank.ai_providers import TextProviderConfig, apply_model_thinking_policy
from mathbank.document_project_parse import run_project_legacy_parse
from mathbank.document_projects import DocumentProjectStore
from mathbank import paper_parse
from mathbank.pdf_legacy_parse import completion_request_binding


@pytest.fixture
def isolated_parser(monkeypatch):
    # Exercise the actual parser without an application, database or network request.
    providers = {name: TextProviderConfig("deepseek", "fake", "FAKE_KEY", "fake-not-a-secret",
        f"https://{name.lower()}.invalid/v1", name, None, name) for name in ("A", "B")}
    current, resolved, posts = ["B"], [], []

    def resolve(name):
        resolved.append(name)
        return providers[name]

    def post(provider, payload, **kwargs):
        posts.append({"provider": provider.model_name, "model": payload["model"],
                      "endpoint": provider.chat_completions_url})
        packet = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(
            {"questions": [{"content": "fake result from " + provider.model_name}]})}}]}
        return SimpleNamespace(json=lambda: deepcopy(packet))

    monkeypatch.setattr(paper_parse, "resolve_text_provider", resolve)
    monkeypatch.setattr(paper_parse, "post_chat_completion", post)
    monkeypatch.setattr(paper_parse, "load_ai_knowledge_catalog", lambda: [])
    monkeypatch.setenv("PREFER_PARSE_MODEL", current[0])
    parser = partial(paper_parse.parse_paper_text_internal, get_current_curriculum=dict)
    return SimpleNamespace(parser=parser, post=post, providers=providers, resolved=resolved, posts=posts)


@pytest.mark.parametrize("captured,changed", [("A", "B"), ("B", "A")])
@experimental_pdf_only
def test_legacy_cache_profile_and_actual_parser_http_share_explicit_provider_snapshot(
        isolated_parser, tmp_path, monkeypatch, captured, changed):
    fixture = isolated_parser
    provider = fixture.providers[captured]
    profile = completion_request_binding(provider, apply_model_thinking_policy(
        {"model": provider.model_name, "reasoning_effort": provider.reasoning_effort}, provider=provider, task="parse"))
    prompt_version = "legacy-source-identities.v1:" + hashlib.sha256(json.dumps(profile, sort_keys=True).encode()).hexdigest()
    # This is the precise race: settings change after the project captured its
    # cache profile but before the retained parser prepares HTTP.
    monkeypatch.setenv("PREFER_PARSE_MODEL", changed)
    store = DocumentProjectStore(tmp_path / "projects")
    raw = b"%PDF-isolated-provider-snapshot"
    project_id = store.create(raw, "fake.pdf", {}, {})["project_id"]
    executions = []

    def executor(cache):
        executions.append(1)
        rows = fixture.parser("1. fake",False,
            request_post=fixture.post,provider_snapshot=provider,
            curriculum_snapshot={},pdf_retry=False,connection_retry=False)
        return {"questions": rows, "partial": False, "preserved_indices": []}

    arguments = {"source_document_sha256": hashlib.sha256(raw).hexdigest(), "prompt_version": prompt_version}
    original = run_project_legacy_parse(store, project_id, "1. fake", [], {}, executor=executor, **arguments)
    assert original["questions"][0]["content"] == "fake result from " + captured
    assert fixture.posts == [{"provider": captured, "model": captured, "endpoint": provider.chat_completions_url}]
    assert fixture.resolved == [], "an explicit parser snapshot must not resolve live settings again"
    monkeypatch.setenv("PREFER_PARSE_MODEL", captured)
    diagnostics = {}
    restored = run_project_legacy_parse(store, project_id, "1. fake", [], {}, executor=executor,
                                       diagnostics=diagnostics, **arguments)
    assert restored == original and len(executions) == len(fixture.posts) == 1
    assert diagnostics["pdf_project_legacy_parse"]["new_calls"] == 0
    assert diagnostics["pdf_project_legacy_parse"]["executor_calls"] == 0


def test_non_project_parser_without_snapshot_keeps_current_settings_behavior(isolated_parser):
    fixture = isolated_parser
    result = fixture.parser("1. fake", False,
        connection_retry=False)
    assert result[0]["content"] == "fake result from B"
    assert fixture.resolved == ["B"] and fixture.posts[0]["provider"] == "B"

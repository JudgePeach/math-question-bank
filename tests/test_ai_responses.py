"""Responses wire contract and local streams, based on Arlen-LT's PR #28 tests."""
import asyncio
import contextlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mathbank.ai_http import AIProviderHTTPError, open_chat_completion, post_chat_completion
from mathbank.ai_providers import resolve_draw_provider, resolve_ocr_provider, resolve_text_provider
from mathbank.ai_responses import responses_payload
from mathbank.ai_stream import SSECompletion


FINAL = {"status": "completed", "output": [{"type": "message", "content": [
    {"type": "output_text", "text": "答案：$x=2$"}]}],
    "usage": {"input_tokens": 8, "output_tokens": 12, "total_tokens": 20}}


@contextlib.contextmanager
def gateway(events=None, *, body=None, status=200):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append((self.path, self.headers["Authorization"],
                             json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(status)
            self.send_header("Content-Type", "application/json" if body is not None else "text/event-stream")
            self.end_headers()
            if body is not None:
                self.wfile.write(json.dumps(body).encode())
            else:
                for event in events:
                    self.wfile.write(("event: " + event["type"] + "\ndata: " + json.dumps(event, ensure_ascii=False) + "\n\n").encode())
                    self.wfile.flush()

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield {"ZHONGZHAN_GPT_API_PROTOCOL": "responses", "ZHONGZHAN_GPT_API_KEY": "test-token", "ZHONGZHAN_GPT_BASE_URL": f"http://127.0.0.1:{server.server_port}/v1"}, received
        finally:
            server.shutdown()
            thread.join(timeout=5)


def test_payload_preserves_system_text_images_and_json_contract():
    payload = {"model": "custom-relay", "max_tokens": 4096, "reasoning_effort": "high",
               "temperature": 0.2, "enable_thinking": True,
               "response_format": {"type": "json_object"}, "messages": [
                   {"role": "system", "content": "忠实转录"},
                   {"role": "user", "content": [{"type": "text", "text": "识别"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA", "detail": "high"}}]}]}
    result = responses_payload(payload)
    assert result == {"model": "custom-relay", "store": False, "stream": True,
                      "instructions": "忠实转录", "max_output_tokens": 4096,
                      "reasoning": {"effort": "high"}, "text": {"format": {"type": "json_object"}},
                      "input": [{"role": "user", "content": [{"type": "input_text", "text": "识别"},
                          {"type": "input_image", "image_url": "data:image/png;base64,AAAA", "detail": "high"}]}]}
    assert "messages" in payload and payload["temperature"] == 0.2


@pytest.mark.parametrize("suffix", ["", "/", "/responses", "/responses/"])
def test_provider_resolution_for_all_tasks(suffix):
    env = {"ZHONGZHAN_GPT_API_PROTOCOL": "responses", "ZHONGZHAN_GPT_API_KEY": "test", "ZHONGZHAN_GPT_BASE_URL": "https://example.test/v1" + suffix,
           "ZHONGZHAN_GPT_OCR_MODEL": "custom/model:high"}
    text = resolve_text_provider("ZHONGZHAN_GPT/custom/model:high", env)
    draw = resolve_draw_provider("ZHONGZHAN_GPT/custom/model:high", env)
    ocr = resolve_ocr_provider("zhongzhan_gpt", env)
    for provider in (text, draw, ocr):
        assert provider.provider_code == "zhongzhan_gpt"
        assert provider.model_name == "custom/model"
        assert provider.reasoning_effort == "high"
        assert provider.chat_completions_url == "https://example.test/v1/responses"
    assert draw.supports_image_input and ocr.supports_image_input


@pytest.mark.parametrize("code", ["zhongzhan_gpt", "zhongzhan_claude"])
@pytest.mark.parametrize("protocol,suffix,expected", [
    ("auto", "/v1", "chat_completions"),
    ("auto", "/gateway/responses", "responses"),
    ("responses", "/v1/chat/completions", "responses"),
    ("chat_completions", "/v1/responses", "chat_completions"),
])
def test_both_relays_freeze_protocol_for_every_task(code, protocol, suffix, expected):
    env = {code.upper() + "_API_KEY": "token", code.upper() + "_BASE_URL": "https://example.test" + suffix,
           code.upper() + "_API_PROTOCOL": protocol, code.upper() + "_OCR_MODEL": "custom:high"}
    providers = [resolve_text_provider(code.upper() + "/custom:high", env),
                 resolve_draw_provider(code.upper() + "/custom:high", env), resolve_ocr_provider(code, env)]
    for provider in providers:
        assert provider.api_protocol == expected
        assert provider.chat_completions_url.endswith("/responses" if expected == "responses" else "/chat/completions")
        assert "/responses/chat/completions" not in provider.chat_completions_url
        assert "/chat/completions/responses" not in provider.chat_completions_url
        env[code.upper() + "_API_PROTOCOL"] = "responses" if expected == "chat_completions" else "chat_completions"
        assert provider.api_protocol == expected


def test_bad_protocol_fails_without_guessing_from_model_name():
    with pytest.raises(ValueError, match="协议"):
        resolve_text_provider("ZHONGZHAN_GPT/custom", {"ZHONGZHAN_GPT_API_PROTOCOL": "typo"})


@pytest.mark.parametrize("stream", [False, True])
def test_actual_http_sse_is_compatible_with_existing_consumers(stream):
    events = [{"type": "response.output_text.delta", "delta": "答案：$x=2$"},
              {"type": "response.completed", "response": FINAL}]
    with gateway(events) as (env, received):
        provider = resolve_text_provider("ZHONGZHAN_GPT/custom", env)
        response = post_chat_completion(provider, {"model": "custom", "messages": [
            {"role": "user", "content": "求解"}]}, timeout=3, stream=stream)
        if stream:
            lines = list(response.iter_lines())
            assert lines[-1] == b"data: [DONE]"
            assert json.loads(lines[0][6:])["choices"][0]["delta"]["content"] == "答案：$x=2$"
            assert json.loads(lines[-2][6:])["choices"][0]["finish_reason"] == "stop"
        else:
            body = response.json()
            assert body["choices"][0]["message"]["content"] == "答案：$x=2$"
            assert body["usage"]["total_tokens"] == 20
        assert received[0][0:2] == ("/v1/responses", "Bearer test-token")
        assert received[0][2]["stream"] is True
        assert received[0][2]["store"] is False


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("kind", ["response.failed", "response.incomplete", "error", "disconnect"])
def test_incomplete_responses_never_report_success(stream, kind):
    events = [] if kind == "disconnect" else [{"type": kind}]
    with gateway(events) as (env, _):
        response = post_chat_completion(resolve_text_provider("ZHONGZHAN_GPT/custom", env),
                                        {"model": "custom", "messages": []}, timeout=3, stream=stream)
        with pytest.raises(ValueError, match="Responses"):
            list(response.iter_lines()) if stream else response.json()


def test_json_response_and_http_error_are_handled_without_provider_body_leaks():
    with gateway(body=FINAL) as (env, _):
        response = post_chat_completion(resolve_text_provider("ZHONGZHAN_GPT/custom", env),
                                       {"model": "custom", "messages": []}, timeout=3)
        assert response.json()["choices"][0]["message"]["content"] == "答案：$x=2$"
    with gateway(body={"error": "sensitive"}, status=401) as (env, _):
        with pytest.raises(AIProviderHTTPError, match="401") as exc:
            post_chat_completion(resolve_text_provider("ZHONGZHAN_GPT/custom", env),
                                 {"model": "custom", "messages": []}, timeout=3)
        assert "sensitive" not in str(exc.value)


def test_stream_can_receive_text_only_in_terminal_event():
    with gateway([{"type": "response.completed", "response": FINAL}]) as (env, _):
        response = post_chat_completion(resolve_text_provider("ZHONGZHAN_GPT/custom", env),
                                       {"model": "custom", "messages": []}, timeout=3, stream=True)
        lines = list(response.iter_lines())
        assert json.loads(lines[0][6:])["choices"][0]["delta"]["content"] == "答案：$x=2$"
        assert lines[-1] == b"data: [DONE]"


@pytest.mark.parametrize("mode", ["stream", "buffered", "json"])
def test_async_client_preserves_the_existing_drawing_response_interface(mode):
    events = [
        {"type": "response.output_text.delta", "delta": "答案："},
        {"type": "response.completed", "response": FINAL},
    ]
    with gateway(events, body=FINAL if mode == "json" else None) as (env, received):
        provider = resolve_draw_provider("ZHONGZHAN_GPT/custom:high", env)

        async def call():
            async with open_chat_completion(provider, {"model": "custom", "messages": []}, timeout=3) as response:
                if mode != "stream":
                    await response.aread()
                    return response.json()
                decoder = SSECompletion()
                async for chunk in response.aiter_bytes(chunk_size=13):
                    decoder.feed(chunk)
                assert decoder.done and decoder.finish_reason == "stop"
                return decoder.response_body()

        result = asyncio.run(call())
        assert result["choices"][0]["message"]["content"] == "答案：$x=2$"
        assert len(received) == 1 and received[0][0] == "/v1/responses"


def test_async_interrupted_stream_closes_without_fallback():
    with gateway([{"type": "response.output_text.delta", "delta": "partial"}]) as (env, received):
        provider = resolve_draw_provider("ZHONGZHAN_GPT/custom", env)

        async def call():
            async with open_chat_completion(provider, {"model": "custom", "messages": []}, timeout=3) as response:
                async for _ in response.aiter_bytes():
                    pass

        with pytest.raises(ValueError, match="连接中断"):
            asyncio.run(call())
        assert [request[0] for request in received] == ["/v1/responses"]


def test_chat_completions_remains_the_default_for_an_existing_relay_base():
    body = {"choices": [{"message": {"content": "chat result"}, "finish_reason": "stop"}]}
    with gateway(body=body) as (env, received):
        env.pop("ZHONGZHAN_GPT_API_PROTOCOL")
        provider = resolve_draw_provider("ZHONGZHAN_GPT/custom", env)
        payload = {"model": "custom", "messages": [{"role": "user", "content": "题目"}]}

        async def call():
            async with open_chat_completion(provider, payload, timeout=3) as response:
                await response.aread()
                return response.json()

        assert post_chat_completion(provider, payload, timeout=3).json() == body
        assert asyncio.run(call()) == body
        assert [(url, request) for url, _, request in received] == [("/v1/chat/completions", payload)] * 2


def test_setting_is_persisted_and_an_old_client_can_omit_it(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from mathbank import settings_api

    path = tmp_path / ".env"
    monkeypatch.setattr(settings_api, "ENV_FILE", path)
    monkeypatch.setattr(settings_api.os, "environ", {})
    app = FastAPI()
    app.get("/settings")(settings_api.get_settings)
    app.post("/settings")(settings_api.save_settings)
    with TestClient(app) as client:
        assert client.get("/settings").json()["zhongzhan_gpt_api_protocol"] == "auto"
        assert client.post("/settings", data={"zhongzhan_gpt_api_protocol": "responses",
                                             "zhongzhan_claude_api_protocol": "chat_completions"}).status_code == 200
        assert client.post("/settings", data={}).status_code == 200
        saved = path.read_text()
        assert saved.count("ZHONGZHAN_GPT_API_PROTOCOL=responses") == 1
        assert client.get("/settings").json()["zhongzhan_claude_api_protocol"] == "chat_completions"
        assert client.post("/settings", data={"zhongzhan_gpt_api_protocol": "typo"}).status_code == 400
        assert path.read_text() == saved

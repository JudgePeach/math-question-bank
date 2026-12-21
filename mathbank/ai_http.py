"""Shared HTTP transport helpers for AI provider requests."""

import os
import ssl
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional, Protocol

import httpx2
import requests

from .ai_responses import AsyncResponsesAdapter, ResponsesAdapter, responses_payload

class ChatProviderConfig(Protocol):
    provider_label: str
    api_key: Optional[str]
    credential_label: str
    chat_completions_url: Optional[str]


class AIProviderHTTPError(RuntimeError):
    """Raised when an AI provider returns a non-success HTTP response."""


def _direct_provider(url: str) -> bool:
    return any(domain in url.lower() for domain in ("aliyuncs.com", "siliconflow"))


def robust_request_post(url: str, *, retry_connection: bool = True, **kwargs):
    """POST with a conservative proxy fallback.

    A response/read failure may happen after the provider has already started
    and billed the request, so non-idempotent POSTs are only retried for an
    explicit proxy failure or a connection-establishment timeout.
    """

    if _direct_provider(url) and "proxies" not in kwargs:
        kwargs["proxies"] = {"http": None, "https": None}

    try:
        return requests.post(url, **kwargs)
    except (
        requests.exceptions.ProxyError,
        requests.exceptions.ConnectTimeout,
    ) as exc:
        if not retry_connection or kwargs.get("proxies") == {"http": None, "https": None}:
            raise
        print(
            f"[Robust Network] Provider connection failed before a response "
            f"(type={type(exc).__name__}). Retrying once without proxies..."
        )
        retry_kwargs = kwargs.copy()
        retry_kwargs["proxies"] = {"http": None, "https": None}
        return requests.post(url, **retry_kwargs)


def robust_request_get(url: str, **kwargs):
    """GET with the project's existing proxy-bypass retry behavior."""

    if _direct_provider(url) and "proxies" not in kwargs:
        kwargs["proxies"] = {"http": None, "https": None}

    try:
        return requests.get(url, **kwargs)
    except requests.exceptions.RequestException as exc:
        if kwargs.get("proxies") == {"http": None, "https": None}:
            raise
        print(
            f"[Robust Network] GET request to {url} failed: {str(exc)}. "
            "Retrying with proxies bypassed..."
        )
        retry_kwargs = kwargs.copy()
        retry_kwargs["proxies"] = {"http": None, "https": None}
        return requests.get(url, **retry_kwargs)


def build_bearer_headers(api_key: str) -> Dict[str, str]:
    """Build the common OpenAI-compatible authorization headers."""

    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }


def _chat_endpoint(provider: ChatProviderConfig) -> tuple[str, Dict[str, str]]:
    if not provider.api_key:
        raise ValueError(f"未配置对应的 API Key ({provider.credential_label})")
    if not provider.chat_completions_url:
        raise ValueError(f"未配置对应的 API Base ({provider.provider_label})")
    return provider.chat_completions_url, build_bearer_headers(provider.api_key)


@asynccontextmanager
async def open_chat_completion(provider: ChatProviderConfig, payload: Dict[str, Any], *, timeout: float):
    """Own one cancellable HTTP request, including connection and body reads."""
    url, headers = _chat_endpoint(provider)
    use_responses = getattr(provider, "api_protocol", "chat_completions") == "responses"
    bundle = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE") or requests.certs.where()
    verify = ssl.create_default_context(capath=bundle) if os.path.isdir(bundle) else ssl.create_default_context(cafile=bundle)
    async with httpx2.AsyncClient(
        headers=headers, timeout=timeout, verify=verify, trust_env=not _direct_provider(url),
        follow_redirects=True,
    ) as client:
        async with client.stream("POST", url, json=responses_payload(payload) if use_responses else payload) as response:
            if response.status_code != 200:
                raise AIProviderHTTPError(f"{provider.provider_label} 接口错误: HTTP {response.status_code}")
            yield AsyncResponsesAdapter(response) if use_responses else response


def post_chat_completion(
    provider: ChatProviderConfig,
    payload: Dict[str, Any],
    *,
    timeout: float,
    stream: bool = False,
    check_status: bool = True,
    provider_name: Optional[str] = None,
    retry_connection: bool = True,
    allow_redirects: bool = True,
):
    """Send one OpenAI-compatible chat completion request.

    Payload construction and response parsing remain the responsibility of the
    calling business flow.  Streaming callers can disable status checking so
    they can preserve their existing SSE error format.
    """

    url, headers = _chat_endpoint(provider)
    use_responses = getattr(provider, "api_protocol", "chat_completions") == "responses"

    request_kwargs = {
        "headers": headers,
        "json": responses_payload(payload) if use_responses else payload,
        "timeout": timeout,
    }
    if stream or use_responses:
        request_kwargs["stream"] = True
    if not retry_connection:
        request_kwargs["retry_connection"] = False
    if not allow_redirects:
        request_kwargs["allow_redirects"] = False

    response = robust_request_post(
        url,
        **request_kwargs,
    )
    if check_status and response.status_code != 200:
        display_name = provider_name or provider.provider_label
        # Provider bodies can echo prompt fragments or internal diagnostics.
        # Keep them out of browser-visible exceptions and logs; a request ID is
        # sufficient for support without exposing user content.
        request_id = ""
        headers = getattr(response, "headers", None)
        if headers:
            request_id = (
                headers.get("x-request-id")
                or headers.get("request-id")
                or headers.get("x-dashscope-request-id")
                or ""
            )
        suffix = f" (request_id={request_id})" if request_id else ""
        if use_responses:
            response.close()
        raise AIProviderHTTPError(
            f"{display_name} 接口错误: HTTP {response.status_code}{suffix}"
        )
    return ResponsesAdapter(response) if use_responses and response.status_code == 200 else response

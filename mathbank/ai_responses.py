"""Responses transport adapter for the existing chat-shaped task contracts.

Based on Arlen-LT's adapter in PR #28.

Always request SSE: Responses gateways may require stream=true and store=false.
Business flows still consume chat JSON or chat SSE, with terminal-state checks.
"""
import json


def responses_payload(payload):
    result = {"model": payload["model"], "store": False, "stream": True}
    instructions, messages = [], []
    for message in payload.get("messages", []):
        role, content = message["role"], message.get("content", "")
        if role in {"system", "developer"}:
            if not isinstance(content, str):
                raise ValueError("Responses 系统提示必须是文本。")
            instructions.append(content)
            continue
        if role not in {"user", "assistant"}:
            raise ValueError("Responses 不支持此消息角色。")
        if isinstance(content, list):
            parts = []
            for part in content:
                if part.get("type") == "text":
                    parts.append({"type": "output_text" if role == "assistant" else "input_text", "text": part["text"]})
                elif part.get("type") == "image_url" and role == "user":
                    image = part["image_url"]
                    parts.append({"type": "input_image", "image_url": image["url"], "detail": image.get("detail", "auto")})
                else:
                    raise ValueError("Responses 不支持此消息内容。")
            content = parts
        messages.append({"role": role, "content": content})
    result["instructions"] = "\n\n".join(instructions)
    result["input"] = messages
    limit = payload.get("max_completion_tokens", payload.get("max_tokens"))
    if limit is not None:
        result["max_output_tokens"] = limit
    effort = payload.get("reasoning_effort")
    if effort and effort != "default":
        result["reasoning"] = {"effort": effort}
    fmt = payload.get("response_format")
    if fmt:
        result["text"] = {"format": ({"type": "json_schema", **fmt["json_schema"]}
                                     if fmt["type"] == "json_schema" else dict(fmt))}
    return result


def chat_result(body):
    if body.get("status") != "completed" or body.get("error"):
        raise ValueError("Responses 响应未完整完成，请核对接口或输出长度设置。")
    text = []
    for item in body.get("output", []):
        if item.get("type") == "message":
            for part in item.get("content", []):
                if part.get("type") == "refusal":
                    raise ValueError("Responses 拒绝了本次请求。")
                if part.get("type") == "output_text":
                    text.append(part.get("text", ""))
    usage = body.get("usage") or {}
    return {"choices": [{"message": {"content": "".join(text)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": usage.get("input_tokens", 0),
                      "completion_tokens": usage.get("output_tokens", 0),
                      "total_tokens": usage.get("total_tokens", 0),
                      "prompt_tokens_details": usage.get("input_tokens_details") or {},
                      "completion_tokens_details": usage.get("output_tokens_details") or {}}}


class _EventReader:
    """Parse Responses SSE lines the same way for both HTTP clients."""

    def __init__(self):
        self.data = []
        self.size = 0

    def push(self, line):
        self.size += len(line)
        if self.size > 32 * 1024 * 1024:
            raise ValueError("Responses 响应超过读取上限。")
        line = line.decode("utf-8") if isinstance(line, bytes) else line
        if not line:
            return self.flush()
        if line.startswith("data:"):
            value = line[5:].lstrip()
            if value != "[DONE]":
                self.data.append(value)
        return None

    def flush(self):
        if not self.data:
            return None
        event = json.loads("\n".join(self.data))
        self.data.clear()
        return event


def _chunk(delta, *, finish_reason=None, usage=None):
    event = {"choices": [{"delta": delta, "finish_reason": finish_reason}]}
    if usage is not None:
        event["usage"] = usage
    return ("data: " + json.dumps(event, ensure_ascii=False)).encode("utf-8")


class _ChatStream:
    def __init__(self):
        self.emitted = []
        self.result = None

    def push(self, event):
        kind = event.get("type", "")
        if kind == "response.output_text.delta":
            delta = event.get("delta", "")
            self.emitted.append(delta)
            return (_chunk({"content": delta}),)
        if kind == "response.reasoning_summary_text.delta":
            return (_chunk({"reasoning_content": event.get("delta", "")}),)
        if kind in {"response.refusal.delta", "response.refusal.done"}:
            raise ValueError("Responses 拒绝了本次请求。")
        if kind in {"error", "response.failed", "response.incomplete", "response.cancelled"}:
            raise ValueError("Responses 响应失败或未完成。")
        if kind != "response.completed":
            return ()
        self.result = chat_result(event["response"])
        content = self.result["choices"][0]["message"]["content"]
        sent = "".join(self.emitted)
        if not content.startswith(sent):
            raise ValueError("Responses 流式内容与最终结果不一致。")
        remaining = (_chunk({"content": content[len(sent):]}),) if len(content) > len(sent) else ()
        return (*remaining, _chunk({}, finish_reason="stop", usage=self.result["usage"]), b"data: [DONE]")

    def complete(self):
        if self.result is None:
            raise ValueError("Responses 连接中断，未收到完整结果。")
        return self.result


class ResponsesAdapter:
    def __init__(self, response):
        self.response = response
        self._result = None

    def __getattr__(self, name):
        return getattr(self.response, name)

    def _events(self):
        reader = _EventReader()
        for line in self.response.iter_lines():
            event = reader.push(line)
            if event is not None:
                yield event
        event = reader.flush()
        if event is not None:
            yield event

    def _is_json(self):
        return "application/json" in self.response.headers.get("Content-Type", "").lower()

    def json(self):
        if self._result is not None:
            return self._result
        try:
            if self._is_json():
                self._result = chat_result(self.response.json())
            else:
                stream = _ChatStream()
                for event in self._events():
                    stream.push(event)
                    if stream.result is not None:
                        break
                self._result = stream.complete()
            return self._result
        finally:
            self.close()

    def iter_lines(self):
        try:
            if self._is_json():
                body = self.json()
                yield _chunk({"content": body["choices"][0]["message"]["content"]})
                yield _chunk({}, finish_reason="stop", usage=body["usage"])
                yield b"data: [DONE]"
                return
            stream = _ChatStream()
            for event in self._events():
                yield from stream.push(event)
                if stream.result is not None:
                    self._result = stream.result
                    return
            stream.complete()
        finally:
            self.close()

    def close(self):
        self.response.close()


class AsyncResponsesAdapter(ResponsesAdapter):
    """Keep the existing async chat response interface and its cancellation."""

    async def _async_events(self):
        reader = _EventReader()
        async for line in self.response.aiter_lines():
            event = reader.push(line)
            if event is not None:
                yield event
        event = reader.flush()
        if event is not None:
            yield event

    async def aread(self):
        if self._result is None:
            if self._is_json():
                await self.response.aread()
                self._result = chat_result(self.response.json())
            else:
                stream = _ChatStream()
                async for event in self._async_events():
                    stream.push(event)
                    if stream.result is not None:
                        break
                self._result = stream.complete()
        return json.dumps(self._result, ensure_ascii=False).encode("utf-8")

    def json(self):
        if self._result is None:
            raise ValueError("请先读取 Responses 内容。")
        return self._result

    async def aiter_bytes(self, chunk_size=None):
        if self._is_json():
            await self.aread()
            yield _chunk({"content": self._result["choices"][0]["message"]["content"]}) + b"\n\n"
            yield _chunk({}, finish_reason="stop", usage=self._result["usage"]) + b"\n\n"
            yield b"data: [DONE]\n\n"
            return
        stream = _ChatStream()
        async for event in self._async_events():
            for line in stream.push(event):
                frame = line + b"\n\n"
                size = chunk_size or len(frame)
                for start in range(0, len(frame), size):
                    yield frame[start:start + size]
            if stream.result is not None:
                self._result = stream.result
                return
        stream.complete()

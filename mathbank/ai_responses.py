"""Responses transport adapter for the existing chat-shaped task contracts.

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
                      "total_tokens": usage.get("total_tokens", 0)}}


class ResponsesAdapter:
    def __init__(self, response):
        self.response = response
        self._result = None

    def __getattr__(self, name):
        return getattr(self.response, name)

    def _events(self):
        data, size = [], 0
        for line in self.response.iter_lines():
            line = line.decode("utf-8") if isinstance(line, bytes) else line
            size += len(line)
            if size > 32 * 1024 * 1024:
                raise ValueError("Responses 响应超过读取上限。")
            if not line:
                if data:
                    yield json.loads("\n".join(data))
                    data = []
            elif line.startswith("data:"):
                value = line[5:].lstrip()
                if value != "[DONE]":
                    data.append(value)
        if data:
            yield json.loads("\n".join(data))

    def _is_json(self):
        return "application/json" in self.response.headers.get("Content-Type", "").lower()

    def json(self):
        if self._result is not None:
            return self._result
        try:
            if self._is_json():
                self._result = chat_result(self.response.json())
            else:
                for event in self._events():
                    kind = event.get("type", "")
                    if kind in {"error", "response.failed", "response.incomplete"}:
                        raise ValueError("Responses 响应失败或未完成。")
                    if kind == "response.completed":
                        self._result = chat_result(event["response"])
                        break
                if self._result is None:
                    raise ValueError("Responses 连接中断，未收到完整结果。")
            return self._result
        finally:
            self.close()

    def iter_lines(self):
        emitted_text = ""
        try:
            if self._is_json():
                body = self.json()
                yield self._chunk({"content": body["choices"][0]["message"]["content"]})
                yield b"data: [DONE]"
                return
            for event in self._events():
                kind = event.get("type", "")
                if kind == "response.output_text.delta":
                    delta = event.get("delta", "")
                    emitted_text += delta
                    yield self._chunk({"content": delta})
                elif kind == "response.reasoning_summary_text.delta":
                    yield self._chunk({"reasoning_content": event.get("delta", "")})
                elif kind == "response.refusal.delta":
                    raise ValueError("Responses 拒绝了本次请求。")
                elif kind in {"error", "response.failed", "response.incomplete"}:
                    raise ValueError("Responses 响应失败或未完成。")
                elif kind == "response.completed":
                    complete = chat_result(event["response"])["choices"][0]["message"]["content"]
                    if not complete.startswith(emitted_text):
                        raise ValueError("Responses 流式内容与最终结果不一致。")
                    if len(complete) > len(emitted_text):
                        yield self._chunk({"content": complete[len(emitted_text):]})
                    yield b"data: [DONE]"
                    return
            raise ValueError("Responses 连接中断，未收到完整结果。")
        finally:
            self.close()

    @staticmethod
    def _chunk(delta):
        return ("data: " + json.dumps({"choices": [{"delta": delta}]}, ensure_ascii=False)).encode("utf-8")

    def close(self):
        self.response.close()

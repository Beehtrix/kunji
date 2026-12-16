"""Any API that speaks the OpenAI chat-completions format.

Covers OpenAI, Gemini (OpenAI-compatible endpoint), Groq, OpenRouter, DeepSeek,
Mistral, xAI, Together, Ollama, LM Studio and custom servers.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

import httpx

from kunji.i18n import t
from kunji.providers.base import (
    Message,
    Provider,
    ProviderError,
    StreamEvent,
    StructuredOutput,
    ToolCall,
    ToolSpec,
    Usage,
    iter_sse_data,
    parse_tool_arguments,
    token_count,
)

# Providers whose API accepts {"type": "json_object"} but not a JSON Schema.
JSON_OBJECT_ONLY = {"deepseek"}


class OpenAICompatProvider(Provider):
    def _headers(self) -> dict[str, str]:
        headers = {"content-type": "application/json"}
        if self.api_key:
            headers["authorization"] = f"Bearer {self.api_key}"
        if self.spec.id == "openrouter":
            headers["x-title"] = "kunji"
        return headers

    def verify_key(self) -> None:
        if self.spec.id != "openrouter":
            self.list_models()
            return
        # OpenRouter's /models is public and answers 200 for any key; /key needs a valid one.
        try:
            response = self.client.get(self._url("/key"), headers=self._headers())
        except httpx.HTTPError as exc:
            raise self._network_error(exc) from exc
        if response.status_code != 200:
            raise self._error_from_response(response)
    def _chat_url(self, model: str) -> str:
        return self._url("/chat/completions")

    def list_models(self) -> list[str]:
        try:
            response = self.client.get(self._url("/models"), headers=self._headers())
        except httpx.HTTPError as exc:
            raise self._network_error(exc) from exc
        if response.status_code != 200:
            raise self._error_from_response(response)
        data = response.json()
        items = data.get("data", data.get("models", [])) if isinstance(data, dict) else data
        ids: list[str] = []
        for item in items or []:
            model_id = item.get("id") or item.get("name") if isinstance(item, dict) else item
            if model_id:
                ids.append(str(model_id).removeprefix("models/"))
        return sorted(set(ids))

    @staticmethod
    def _content(m: Message) -> str | list[dict[str, Any]]:
        """Plain text, or content parts with base64 `image_url` data URLs when images are sent."""
        images = m.sent_images()
        text = m.wire_text()
        if not images:
            return text
        parts: list[dict[str, Any]] = [
            {"type": "image_url", "image_url": {"url": i.data_url()}} for i in images
        ]
        if text:
            parts.append({"type": "text", "text": text})
        return parts

    @classmethod
    def _wire_messages(cls, m: Message) -> list[dict[str, Any]]:
        """One message in chat-completions format; each tool result is its own `tool` message."""
        if m.results:
            out: list[dict[str, Any]] = [
                {"role": "tool", "tool_call_id": r.call_id, "content": r.content} for r in m.results
            ]
            if m.content or m.images:
                out.append({"role": m.role, "content": cls._content(m)})
            return out
        if m.calls:
            return [
                {
                    "role": "assistant",
                    "content": m.content or None,
                    "tool_calls": [
                        {
                            "id": c.id,
                            "type": "function",
                            "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                        }
                        for c in m.calls
                    ],
                }
            ]
        return [{"role": m.role, "content": cls._content(m)}]

    def _body(
        self,
        model: str,
        messages: list[Message],
        system: str,
        max_tokens: int,
        include_usage: bool,
        structured: StructuredOutput | None = None,
        reasoning: str = "off",
        tools: list[ToolSpec] | None = None,
    ) -> dict[str, Any]:
        msgs: list[dict[str, Any]] = [{"role": "system", "content": system}] if system else []
        for m in messages:
            msgs += self._wire_messages(m)
        body: dict[str, Any] = {"model": model, "messages": msgs, "stream": True}
        # OpenAI's newer models require max_completion_tokens; others use max_tokens.
        body["max_completion_tokens" if self.spec.id in ("openai", "azure") else "max_tokens"] = (
            max_tokens
        )
        body["max_completion_tokens" if self.spec.id == "openai" else "max_tokens"] = max_tokens
        if structured is not None:
            if structured.schema is None:
                body["response_format"] = {"type": "json_object"}
            else:
                body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "kunji_output", "schema": structured.schema},
                }
        if reasoning in ("low", "medium", "high"):
            body["reasoning_effort"] = reasoning
        if include_usage:
            body["stream_options"] = {"include_usage": True}
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.schema,
                    },
                }
                for t in tools
            ]
        return body

    def stream(
        self,
        model: str,
        messages: list[Message],
        system: str = "",
        max_tokens: int = 4096,
        structured: StructuredOutput | None = None,
        reasoning: str = "off",
        tools: list[ToolSpec] | None = None,
    ) -> Iterator[StreamEvent]:
        if (
            structured is not None
            and structured.schema is not None
            and self.spec.id in JSON_OBJECT_ONLY
        ):
            raise ProviderError(
                t("ask.json.no_schema", provider=self.spec.name),
                hint=t("ask.json.no_schema_hint"),
            )
        include_usage = True
        for _attempt in range(2):
            body = self._body(
                model, messages, system, max_tokens, include_usage, structured, reasoning, tools
            )
            try:
                with self.client.stream(
                    "POST", self._chat_url(model), json=body, headers=self._headers()
                ) as response:
                    if response.status_code == 400 and include_usage:
                        response.read()
                        if "stream_options" in response.text or "include_usage" in response.text:
                            include_usage = False  # provider does not support it; retry
                            continue
                        raise (
                            self._tools_rejected(response)
                            if tools
                            else self._structured_refusal(response, model, structured)
                        )
                    if response.status_code == 400 and tools:
                        raise self._tools_rejected(response)
                    if response.status_code != 200:
                        raise self._structured_refusal(response, model, structured)
                    yield from self._parse(response)
                    return
            except httpx.HTTPError as exc:
                raise self._network_error(exc) from exc

    def _structured_refusal(
        self, response: httpx.Response, model: str, structured: StructuredOutput | None
    ) -> ProviderError:
        """The provider's error; a 400/422 about response_format becomes a clear 'unsupported'."""
        err = self._error_from_response(response)
        if structured is not None and response.status_code in (400, 422):
            mentioned = "response_format" in response.text or "json_schema" in response.text
            if mentioned or "schema" in err.message.lower() or "json" in err.message.lower():
                return ProviderError(
                    t(
                        "ask.json.unsupported",
                        model=f"{self.spec.id}:{model}",
                        message=err.message,
                    ),
                    status=response.status_code,
                    hint=t("ask.json.unsupported_hint"),
                )
        return err

    def _tools_rejected(self, response: httpx.Response) -> ProviderError:
        """A 400 on a request that carried `tools`: say so, since retrying without them would
        give a wrong answer."""
        err = self._error_from_response(response)  # message is already redacted
        err.hint = "This model or server doesn't support tools."
        return err

    @staticmethod
    def _flush(pending: dict[int, dict[str, Any]]) -> Iterator[StreamEvent]:
        for index in sorted(pending):
            entry = pending[index]
            arguments, error = parse_tool_arguments("".join(entry["parts"]))
            call_id = entry["id"] or f"call_{uuid.uuid4().hex[:24]}"
            yield StreamEvent(tool_call=ToolCall(call_id, entry["name"], arguments, error))
        pending.clear()

    def _parse(self, response: httpx.Response) -> Iterator[StreamEvent]:
        # Tool calls arrive as fragments keyed by `index`; buffer them until the step ends.
        pending: dict[int, dict[str, Any]] = {}
        for data in iter_sse_data(response):
            if data == "[DONE]":
                break
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and obj.get("error"):
                err = obj["error"]
                msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                raise ProviderError(f"{self.spec.name}: {msg}")
            for choice in obj.get("choices") or []:
                delta = choice.get("delta") or {}
                # DeepSeek, Qwen and others send `reasoning_content`; OpenRouter sends `reasoning`.
                thought = delta.get("reasoning_content") or delta.get("reasoning")
                if thought and isinstance(thought, str):
                    yield StreamEvent(thinking=thought)
                text = delta.get("content")
                if text:
                    yield StreamEvent(text=text)
                for frag in delta.get("tool_calls") or []:
                    if not isinstance(frag, dict):
                        continue
                    index = frag.get("index")
                    index = index if isinstance(index, int) else len(pending)
                    entry = pending.setdefault(index, {"id": "", "name": "", "parts": []})
                    function = frag.get("function") or {}
                    if frag.get("id"):
                        entry["id"] = str(frag["id"])
                    if function.get("name"):
                        entry["name"] = str(function["name"])
                    if function.get("arguments"):
                        entry["parts"].append(str(function["arguments"]))
                # Some compatible servers end with "stop" instead of "tool_calls".
                if choice.get("finish_reason") and pending:
                    yield from self._flush(pending)
            usage = obj.get("usage")
            if isinstance(usage, dict):
                # prompt_tokens already includes cached tokens; completion_tokens already
                # includes reasoning tokens. The *_details objects may be missing or null.
                prompt_details = usage.get("prompt_tokens_details")
                completion_details = usage.get("completion_tokens_details")
                prompt_details = prompt_details if isinstance(prompt_details, dict) else {}
                completion_details = (
                    completion_details if isinstance(completion_details, dict) else {}
                )
                yield StreamEvent(
                    usage=Usage(
                        input_tokens=int(usage.get("prompt_tokens") or 0),
                        output_tokens=int(usage.get("completion_tokens") or 0),
                        cached_tokens=token_count(prompt_details.get("cached_tokens")),
                        cache_write_tokens=token_count(prompt_details.get("cache_write_tokens")),
                        reasoning_tokens=token_count(completion_details.get("reasoning_tokens")),
                    )
                )
        yield from self._flush(pending)

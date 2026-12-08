"""Anthropic Messages API (native format)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import httpx

from kunji.i18n import t
from kunji.providers.base import (
    THINKING_BUDGETS,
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

ANTHROPIC_VERSION = "2023-06-01"
STRUCTURED_TOOL = "kunji_output"


def _count(usage: dict[str, Any], start: dict[str, Any], name: str) -> int:
    return token_count(usage.get(name) or start.get(name))


CACHE_CONTROL = {"type": "ephemeral"}


class AnthropicProvider(Provider):
    prompt_cache = True  # mark cache breakpoints (providers.anthropic.prompt_cache)

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key or "",
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }

    def list_models(self) -> list[str]:
        try:
            response = self.client.get(
                self._url("/v1/models"), params={"limit": 1000}, headers=self._headers()
            )
        except httpx.HTTPError as exc:
            raise self._network_error(exc) from exc
        if response.status_code != 200:
            raise self._error_from_response(response)
        return sorted({item["id"] for item in response.json().get("data", []) if "id" in item})

    @staticmethod
    def _content(m: Message) -> str | list[dict[str, Any]]:
        """Plain text, or `image` blocks (base64 source) followed by a text block."""
        images = m.sent_images()
        text = m.wire_text()
        if not images:
            return text
        blocks: list[dict[str, Any]] = [
            {
                "type": "image",
                "source": {"type": "base64", "media_type": i.media_type, "data": i.data_b64()},
            }
            for i in images
        ]
        if text:
            blocks.append({"type": "text", "text": text})
        return blocks

    @staticmethod
    def _mark(content: str | list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Content as blocks, with a cache breakpoint on the last one."""
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
        if not blocks:
            return blocks
        return [*blocks[:-1], {**blocks[-1], "cache_control": CACHE_CONTROL}]

    @classmethod
    def _wire_message(cls, m: Message) -> dict[str, Any]:
        """One message in the Messages API format. Tool results are `tool_result` blocks placed
        first; an assistant's calls are `tool_use` blocks after its text."""
        if m.results:
            blocks: list[dict[str, Any]] = [
                {
                    "type": "tool_result",
                    "tool_use_id": r.call_id,
                    "content": r.content,
                    "is_error": r.is_error,
                }
                for r in m.results
            ]
            if m.content or m.images:
                extra = cls._content(m)
                blocks += [{"type": "text", "text": extra}] if isinstance(extra, str) else extra
            return {"role": m.role, "content": blocks}
        if m.calls:
            blocks = [{"type": "text", "text": m.content}] if m.content else []
            blocks += [
                {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
                for c in m.calls
            ]
            return {"role": m.role, "content": blocks}
        return {"role": m.role, "content": cls._content(m)}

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
        budget = THINKING_BUDGETS.get(reasoning, 0)
        if budget:
            # max_tokens must exceed the thinking budget, so keep room for the answer on top.
            max_tokens = max_tokens + budget if max_tokens <= budget else max_tokens
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [self._wire_message(m) for m in messages],
            "stream": True,
        }
        if budget:
            body["thinking"] = {"type": "enabled", "budget_tokens": budget}  # no temperature
        if tools:
            body["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.schema}
                for t in tools
            ]
        if system:
            body["system"] = (
                [{"type": "text", "text": system, "cache_control": CACHE_CONTROL}]
                if self.prompt_cache
                else system
            )
        if self.prompt_cache and len(messages) > 1:
            # The last message before the new one is stable: the next turn repeats it unchanged.
            # An empty one cannot carry a breakpoint (the API rejects empty text blocks).
            stable = body["messages"][-2]
            if stable["content"]:
                stable["content"] = self._mark(stable["content"])
        if structured is not None:
            schema = structured.schema if structured.schema is not None else {"type": "object"}
            if schema.get("type") != "object":
                raise ProviderError(
                    t("ask.json.anthropic_object"),
                    hint=t("ask.json.anthropic_object_hint"),
                )
            # Tool-forced output: the model must "call" this tool, and its input is the answer.
            body["tools"] = [
                {
                    "name": STRUCTURED_TOOL,
                    "description": "Return the answer as JSON.",
                    "input_schema": schema,
                }
            ]
            body["tool_choice"] = {
                "type": "tool",
                "name": STRUCTURED_TOOL,
                "disable_parallel_tool_use": True,
            }
        try:
            with self.client.stream(
                "POST", self._url("/v1/messages"), json=body, headers=self._headers()
            ) as response:
                if response.status_code == 400 and tools:
                    err = self._error_from_response(response)
                    err.hint = "This model or server doesn't support tools."
                    raise err
                if response.status_code != 200:
                    raise self._error_from_response(response)
                yield from self._parse(response, structured=structured is not None)
        except httpx.HTTPError as exc:
            raise self._network_error(exc) from exc

    def _parse(
        self, response: httpx.Response, *, structured: bool = False
    ) -> Iterator[StreamEvent]:
        start: dict[str, Any] = {}
        # tool_use blocks by content-block index: id, name and the JSON fragments so far
        blocks: dict[int, dict[str, Any]] = {}
        for data in iter_sse_data(response):
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                continue
            kind = obj.get("type")
            if kind == "message_start":
                start = (obj.get("message") or {}).get("usage") or {}
            elif kind == "content_block_start":
                block = obj.get("content_block") or {}
                if block.get("type") == "tool_use":
                    blocks[obj.get("index", len(blocks))] = {
                        "id": str(block.get("id") or ""),
                        "name": str(block.get("name") or ""),
                        "parts": [],
                    }
            elif kind == "content_block_delta":
                delta = obj.get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    yield StreamEvent(text=delta["text"])
                elif delta.get("type") == "thinking_delta" and delta.get("thinking"):
                    yield StreamEvent(thinking=delta["thinking"])
                elif delta.get("type") == "input_json_delta" and delta.get("partial_json"):
                    if structured:
                        # The forced structured-output tool: its input is the answer itself.
                        yield StreamEvent(text=delta["partial_json"])
                    else:
                        pending = blocks.get(obj.get("index"))
                        if pending is not None:
                            pending["parts"].append(str(delta["partial_json"]))
            elif kind == "content_block_stop":
                done = blocks.pop(obj.get("index"), None)
                if done is not None and not structured:
                    arguments, error = parse_tool_arguments("".join(done["parts"]))
                    yield StreamEvent(
                        tool_call=ToolCall(done["id"], done["name"], arguments, error)
                    )
            elif kind == "message_delta":
                # message_start carries the input counts; message_delta usage is cumulative
                # and may repeat them, so prefer its values when present.
                usage = obj.get("usage") or {}

                # Anthropic's input_tokens EXCLUDES cache reads and writes, so add them back
                # to get the total input (the breakdown fields are subsets of it).
                cached = _count(usage, start, "cache_read_input_tokens")
                written = _count(usage, start, "cache_creation_input_tokens")
                yield StreamEvent(
                    usage=Usage(
                        input_tokens=_count(usage, start, "input_tokens") + cached + written,
                        output_tokens=int(usage.get("output_tokens") or 0),
                        cached_tokens=cached,
                        cache_write_tokens=written,
                    )
                )
            elif kind == "error":
                err = obj.get("error") or {}
                retryable = err.get("type") in {"overloaded_error", "rate_limit_error"}
                raise ProviderError(
                    f"{self.spec.name}: {err.get('message', 'stream error')}", retryable=retryable
                )
            elif kind == "message_stop":
                break

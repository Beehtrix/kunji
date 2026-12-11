"""Tool calling in the OpenAI-compatible and Anthropic providers (PR 1 of #61)."""

import json

import httpx
import pytest

from kunji.providers import (
    BUILTIN,
    Message,
    ProviderError,
    ToolCall,
    ToolResult,
    ToolSpec,
    make_provider,
)
from kunji.providers.base import parse_tool_arguments

SPEC = ToolSpec(
    "read_file",
    "Read a file",
    {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
)


def sse(*events: dict | str) -> bytes:
    lines = []
    for e in events:
        lines.append("data: " + (e if isinstance(e, str) else json.dumps(e)))
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


def oa_provider(chunks, seen=None, status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "bad sk-secret-1234567890"}})
        return httpx.Response(200, content=chunks)

    return make_provider(
        BUILTIN["openai"], api_key="sk-secret-1234567890", transport=httpx.MockTransport(handler)
    )


def an_provider(chunks, seen=None, status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "nope"}})
        return httpx.Response(200, content=chunks)

    provider = make_provider(
        BUILTIN["anthropic"], api_key="sk-ant-abcdefghijkl", transport=httpx.MockTransport(handler)
    )
    # These tests pin the plain wire format; prompt caching has its own test file.
    provider.prompt_cache = False
    return provider


def calls_of(events):
    return [e.tool_call for e in events if e.tool_call]


def oa_delta(*tool_calls, finish=None):
    choice: dict = {"delta": {"tool_calls": list(tool_calls)}}
    if finish:
        choice["finish_reason"] = finish
    return {"choices": [choice]}


def frag(index, args=None, id=None, name=None):
    f: dict = {"index": index}
    if id:
        f["id"] = id
    function: dict = {}
    if name:
        function["name"] = name
    if args is not None:
        function["arguments"] = args
    f["function"] = function
    return f


# parse_tool_arguments ---------------------------------------------------------------------


def test_parse_tool_arguments():
    assert parse_tool_arguments('{"a": 1}') == ({"a": 1}, None)
    assert parse_tool_arguments("  ") == ({}, None)
    args, err = parse_tool_arguments('{"a": ')
    assert args == {} and err and "not valid JSON" in err
    assert parse_tool_arguments("[1]")[1] == "The tool arguments must be a JSON object."


# OpenAI-compatible: streaming -------------------------------------------------------------


def test_openai_one_call_split_mid_token():
    body = sse(
        oa_delta(frag(0, "", id="call_1", name="read_file")),
        oa_delta(frag(0, '{"pa')),
        oa_delta(frag(0, 'th": "a.t')),
        oa_delta(frag(0, 'xt"}'), finish="tool_calls"),
        {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 3}},
        "[DONE]",
    )
    events = list(oa_provider(body).stream("m", [Message("user", "x")], tools=[SPEC]))
    assert calls_of(events) == [ToolCall("call_1", "read_file", {"path": "a.txt"})]
    assert events[-1].usage is not None


def test_openai_two_parallel_calls():
    body = sse(
        oa_delta(frag(0, "", id="a", name="read_file"), frag(1, "", id="b", name="list_dir")),
        oa_delta(frag(1, '{"path": "d"}')),
        oa_delta(frag(0, '{"path": "f"}'), finish="tool_calls"),
        "[DONE]",
    )
    calls = calls_of(oa_provider(body).stream("m", [Message("user", "x")], tools=[SPEC]))
    assert calls == [
        ToolCall("a", "read_file", {"path": "f"}),
        ToolCall("b", "list_dir", {"path": "d"}),
    ]


def test_openai_args_in_one_chunk():
    body = sse(
        oa_delta(frag(0, '{"path": "x"}', id="c", name="read_file"), finish="tool_calls"),
        "[DONE]",
    )
    calls = calls_of(oa_provider(body).stream("m", [Message("user", "x")], tools=[SPEC]))
    assert calls == [ToolCall("c", "read_file", {"path": "x"})]


def test_openai_missing_id_is_generated():
    body = sse(oa_delta(frag(0, "{}", name="read_file"), finish="tool_calls"), "[DONE]")
    (call,) = calls_of(oa_provider(body).stream("m", [Message("user", "x")], tools=[SPEC]))
    assert call.id and call.name == "read_file" and call.error is None


def test_openai_invalid_json_sets_error():
    body = sse(oa_delta(frag(0, '{"path": ', id="c", name="read_file"), finish="tool_calls"))
    (call,) = calls_of(oa_provider(body).stream("m", [Message("user", "x")], tools=[SPEC]))
    assert call.arguments == {} and call.error and "not valid JSON" in call.error


def test_openai_call_after_text_and_flush_on_stop_and_end():
    body = sse(
        {"choices": [{"delta": {"content": "Let me look. "}}]},
        oa_delta(frag(0, "{}", id="c", name="list_dir"), finish="stop"),
        "[DONE]",
    )
    events = list(oa_provider(body).stream("m", [Message("user", "x")], tools=[SPEC]))
    assert events[0].text == "Let me look. "
    assert len(calls_of(events)) == 1
    # no finish_reason at all: flushed when the stream ends
    body = sse(oa_delta(frag(0, "{}", id="c", name="list_dir")))
    assert len(calls_of(oa_provider(body).stream("m", [Message("user", "x")], tools=[SPEC]))) == 1


def test_openai_error_mid_stream_emits_no_partial_call():
    body = sse(
        oa_delta(frag(0, '{"pa', id="c", name="read_file")),
        {"error": {"message": "overloaded"}},
    )
    seen = []
    with pytest.raises(ProviderError):
        for event in oa_provider(body).stream("m", [Message("user", "x")], tools=[SPEC]):
            seen.append(event)
    assert calls_of(seen) == []


# OpenAI-compatible: request ---------------------------------------------------------------


def test_openai_tools_none_body_is_unchanged():
    seen: list = []
    msgs = [Message("user", "hi"), Message("assistant", "yo"), Message("user", "again")]
    list(oa_provider(sse("[DONE]"), seen).stream("gpt-x", msgs, system="sys"))
    assert seen[0] == {
        "model": "gpt-x",
        "messages": [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "yo"},
            {"role": "user", "content": "again"},
        ],
        "stream": True,
        "max_completion_tokens": 4096,
        "stream_options": {"include_usage": True},
    }
    seen.clear()
    list(oa_provider(sse("[DONE]"), seen).stream("gpt-x", msgs, system="sys", tools=[]))
    assert "tools" not in seen[0]


def test_openai_request_conversion():
    seen: list = []
    msgs = [
        Message("user", "read it"),
        Message("assistant", "", calls=[ToolCall("c1", "read_file", {"path": "a"})]),
        Message(
            "user",
            "",
            results=[ToolResult("c1", "contents"), ToolResult("c2", "boom", is_error=True)],
        ),
    ]
    list(oa_provider(sse("[DONE]"), seen).stream("m", msgs, tools=[SPEC]))
    body = seen[0]
    assert body["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "read_file",
                "description": "Read a file",
                "parameters": SPEC.schema,
            },
        }
    ]
    assert body["messages"][1] == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "c1",
                "type": "function",
                "function": {"name": "read_file", "arguments": '{"path": "a"}'},
            }
        ],
    }
    assert body["messages"][2:] == [
        {"role": "tool", "tool_call_id": "c1", "content": "contents"},
        {"role": "tool", "tool_call_id": "c2", "content": "boom"},
    ]


def test_openai_tools_rejected_hint_and_no_retry():
    seen: list = []
    with pytest.raises(ProviderError) as info:
        list(oa_provider(b"", seen, status=400).stream("m", [Message("user", "x")], tools=[SPEC]))
    assert "doesn't support tools" in info.value.hint
    assert "sk-secret-1234567890" not in info.value.message
    assert len(seen) == 1 and "tools" in seen[0]


def test_openai_stream_options_retry_kept_with_tools():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if "stream_options" in body:
            return httpx.Response(400, json={"error": {"message": "Unknown field stream_options"}})
        return httpx.Response(200, content=sse("[DONE]"))

    p = make_provider(
        BUILTIN["openai"], api_key="sk-x-1234567890", transport=httpx.MockTransport(handler)
    )
    list(p.stream("m", [Message("user", "x")], tools=[SPEC]))
    assert len(calls) == 2 and "tools" in calls[1] and "stream_options" not in calls[1]


# Anthropic --------------------------------------------------------------------------------


def tool_use_start(index, id, name):
    return {
        "type": "content_block_start",
        "index": index,
        "content_block": {"type": "tool_use", "id": id, "name": name, "input": {}},
    }


def json_delta(index, part):
    return {
        "type": "content_block_delta",
        "index": index,
        "delta": {"type": "input_json_delta", "partial_json": part},
    }


def stop(index):
    return {"type": "content_block_stop", "index": index}


def test_anthropic_text_then_two_calls():
    body = sse(
        {"type": "message_start", "message": {"usage": {"input_tokens": 9}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "Checking."},
        },
        stop(0),
        tool_use_start(1, "tu_1", "read_file"),
        json_delta(1, ""),
        json_delta(1, '{"pa'),
        tool_use_start(2, "tu_2", "list_dir"),
        json_delta(1, 'th": "a"}'),
        stop(1),
        json_delta(2, '{"path": "d"}'),
        stop(2),
        {
            "type": "message_delta",
            "delta": {"stop_reason": "tool_use"},
            "usage": {"output_tokens": 4},
        },
        {"type": "message_stop"},
    )
    events = list(an_provider(body).stream("m", [Message("user", "x")], tools=[SPEC]))
    assert events[0].text == "Checking."
    assert calls_of(events) == [
        ToolCall("tu_1", "read_file", {"path": "a"}),
        ToolCall("tu_2", "list_dir", {"path": "d"}),
    ]
    assert events[-1].usage is not None and events[-1].usage.output_tokens == 4


def test_anthropic_no_input_and_invalid_json():
    body = sse(
        tool_use_start(0, "t1", "list_dir"),
        stop(0),
        tool_use_start(1, "t2", "read_file"),
        json_delta(1, '{"path": '),
        stop(1),
    )
    first, second = calls_of(an_provider(body).stream("m", [Message("user", "x")], tools=[SPEC]))
    assert first == ToolCall("t1", "list_dir", {})
    assert second.error and "not valid JSON" in second.error


def test_anthropic_error_mid_stream_emits_no_partial_call():
    body = sse(
        tool_use_start(0, "t1", "read_file"),
        json_delta(0, '{"pa'),
        {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}},
    )
    seen = []
    with pytest.raises(ProviderError):
        for event in an_provider(body).stream("m", [Message("user", "x")], tools=[SPEC]):
            seen.append(event)
    assert calls_of(seen) == []


def test_anthropic_tools_none_body_is_unchanged():
    seen: list = []
    msgs = [Message("user", "hi"), Message("assistant", "yo"), Message("user", "again")]
    list(an_provider(sse({"type": "message_stop"}), seen).stream("claude-x", msgs, system="sys"))
    assert seen[0] == {
        "model": "claude-x",
        "max_tokens": 4096,
        "messages": [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "yo"},
            {"role": "user", "content": "again"},
        ],
        "stream": True,
        "system": "sys",
    }


def test_anthropic_request_conversion():
    seen: list = []
    msgs = [
        Message("user", "read it"),
        Message("assistant", "ok", calls=[ToolCall("t1", "read_file", {"path": "a"})]),
        Message(
            "user",
            "thanks",
            results=[ToolResult("t1", "contents"), ToolResult("t2", "boom", is_error=True)],
        ),
    ]
    list(an_provider(sse({"type": "message_stop"}), seen).stream("m", msgs, tools=[SPEC]))
    body = seen[0]
    assert body["tools"] == [
        {"name": "read_file", "description": "Read a file", "input_schema": SPEC.schema}
    ]
    assert body["messages"][1] == {
        "role": "assistant",
        "content": [
            {"type": "text", "text": "ok"},
            {"type": "tool_use", "id": "t1", "name": "read_file", "input": {"path": "a"}},
        ],
    }
    # tool_result blocks come first, then any text
    assert body["messages"][2] == {
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "contents", "is_error": False},
            {"type": "tool_result", "tool_use_id": "t2", "content": "boom", "is_error": True},
            {"type": "text", "text": "thanks"},
        ],
    }


def test_anthropic_tools_rejected_hint():
    with pytest.raises(ProviderError) as info:
        list(an_provider(b"", status=400).stream("m", [Message("user", "x")], tools=[SPEC]))
    assert "doesn't support tools" in info.value.hint

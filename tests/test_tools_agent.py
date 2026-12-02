"""The tool loop (PR 2 of #61). The provider is always a mocked transport; nothing is sent."""

import json
from pathlib import Path

import pytest

from kunji import usage
from kunji.agent import AgentHooks, Decision, run_tool_turn
from kunji.config import Config
from kunji.providers import BUILTIN, Message, ProviderError
from kunji.tools import (
    BUILTIN_TOOLS,
    MAX_RESULT_BYTES,
    MAX_TOTAL_RESULT_BYTES,
    READ,
    WRITE,
    Tool,
    ToolContext,
    ToolSession,
)
from tools_helpers import Server, call_step, text_step

SPEC = BUILTIN["ollama"]


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.txt").write_text("alpha contents", encoding="utf-8")
    (root / "sub").mkdir()
    (root / "sub" / "b.txt").write_text("bravo", encoding="utf-8")
    return root


def make_session(root: Path, *tools, max_steps=8, allow=()):
    ctx = ToolContext([root.resolve()], [Path(p).resolve() for p in allow], [], root.parent / "h")
    return ToolSession(list(tools) or list(BUILTIN_TOOLS.values()), ctx, max_steps)


def go(server, session, approve, hooks=None, messages=None):
    cfg = Config.load()
    messages = messages if messages is not None else [Message("user", "read a.txt")]
    result = run_tool_turn(
        cfg, SPEC, "llama", messages, "", session, approve, hooks, transport=server.transport
    )
    return result, messages


def allow(_request):
    return Decision.ALLOW


def tool_results_in(request_body):
    return [m for m in request_body["messages"] if m["role"] == "tool"]


def test_nothing_runs_until_approved_then_result_goes_back(proj):
    ran = []
    real = BUILTIN_TOOLS["read_file"]

    def spy(args, ctx):
        ran.append(args)
        return real.run(args, ctx)

    tool = Tool(real.name, real.description, real.schema, READ, spy, real.check, real.summary)
    seen_at_approval = []

    def approve(request):
        seen_at_approval.append(len(ran))  # must still be 0 when the user is asked
        assert request.summary == "a.txt"
        return Decision.ALLOW

    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), text_step("It says alpha."))
    result, messages = go(server, make_session(proj, tool), approve)
    assert seen_at_approval == [0] and len(ran) == 1
    assert result.text == "It says alpha." and result.steps == 2 and result.stopped == ""
    second = tool_results_in(server.requests[1])
    assert second[0]["tool_call_id"] == "c1" and second[0]["content"] == "alpha contents"
    assert [m.role for m in messages] == ["user", "assistant", "user"]
    assert messages[1].calls and messages[2].results


def test_deny_never_executes_and_tells_the_model(proj):
    ran = []
    real = BUILTIN_TOOLS["read_file"]
    tool = Tool(
        real.name,
        real.description,
        real.schema,
        READ,
        lambda a, c: ran.append(a) or "x",
        real.check,
        real.summary,
    )
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), text_step("ok without it"))
    result, _ = go(server, make_session(proj, tool), lambda r: Decision.DENY)
    assert ran == []
    sent = tool_results_in(server.requests[1])[0]
    assert sent["content"] == "The user denied this call"
    assert result.text == "ok without it"
    assert result.runs[0].status == "denied"


def test_stop_ends_loop_and_answers_every_call(proj):
    server = Server(
        call_step(("c1", "read_file", {"path": "a.txt"}), ("c2", "list_dir", {"path": "."})),
        text_step("never"),
    )
    asked = []

    def approve(request):
        asked.append(request.call.id)
        return Decision.STOP

    result, messages = go(server, make_session(proj), approve)
    assert asked == ["c1"]  # c2 is not even offered
    assert len(server.requests) == 1 and result.stopped == "user"
    assert [r.call_id for r in messages[2].results] == ["c1", "c2"]
    assert all(r.is_error for r in messages[2].results)
    assert result.text.startswith("(Tool use stopped")


def test_always_allow_is_memory_only_and_read_only(proj):
    asked = []

    def approve(request):
        asked.append(request.call.id)
        return Decision.ALWAYS

    server = Server(
        call_step(("c1", "read_file", {"path": "a.txt"})),
        call_step(("c2", "read_file", {"path": "sub/b.txt"})),
        text_step(),
    )
    session = make_session(proj)
    result, _ = go(server, session, approve)
    assert asked == ["c1"] and result.steps == 3
    assert session.always == {"read_file"}
    assert "always" not in json.dumps(Config.load().data)  # nothing written to config
    # A write tool can never be always-allowed: it asks every time.
    ran = []
    write = Tool(
        "write_x",
        "w",
        {"type": "object", "properties": {}},
        WRITE,
        lambda a, c: ran.append(1) or "ok",
        lambda a, c: None,
        lambda a: "x",
    )
    asked.clear()
    server = Server(call_step(("w1", "write_x", {})), call_step(("w2", "write_x", {})), text_step())
    session = make_session(proj, write)
    go(server, session, approve)
    assert asked == ["w1", "w2"] and len(ran) == 2 and session.always == set()


def test_parallel_calls_are_approved_in_order_and_are_one_step(proj):
    order = []

    def approve(request):
        order.append(request.call.id)
        return Decision.ALLOW

    server = Server(
        call_step(
            ("c1", "read_file", {"path": "a.txt"}), ("c2", "read_file", {"path": "sub/b.txt"})
        ),
        text_step(),
    )
    usage_before = len(usage.entries())
    result, _ = go(server, make_session(proj), approve)
    assert order == ["c1", "c2"] and result.steps == 2
    assert [m["tool_call_id"] for m in tool_results_in(server.requests[1])] == ["c1", "c2"]
    assert len(usage.entries()) - usage_before == 2  # a row per request, not per call


def test_each_step_writes_its_own_ledger_row(proj):
    server = Server(
        call_step(("c1", "read_file", {"path": "a.txt"}), prompt=100, out=10),
        call_step(("c2", "list_dir", {"path": "."}), prompt=200, out=20),
        text_step(prompt=300, out=30),
    )
    result, _ = go(server, make_session(proj), allow)
    rows = usage.entries()
    assert [(r["in"], r["out"]) for r in rows] == [(100, 10), (200, 20), (300, 30)]
    assert (result.usage.input_tokens, result.usage.output_tokens) == (600, 60)
    assert result.last_usage.input_tokens == 300
    assert result.steps == 3 and len(result.step_costs) == 3


def test_budget_is_checked_before_every_step(proj):
    checks = []

    def budget_ok(spec):
        checks.append(1)
        return len(checks) < 2  # fine for the first request, blocked for the second

    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), text_step("never"))
    result, messages = go(server, make_session(proj), allow, AgentHooks(budget_ok=budget_ok))
    assert len(checks) == 2 and len(server.requests) == 1
    assert result.stopped == "budget" and "budget" in result.text
    assert messages[-1].results and messages[-1].results[0].content == "alpha contents"
    assert len(usage.entries()) == 1


def test_step_limit_asks_and_never_extends_silently(proj):
    bodies = [call_step((f"c{i}", "list_dir", {"path": "."})) for i in range(10)]
    server = Server(*bodies)
    asked = []

    def no_more(n):
        asked.append(n)
        return False

    result, _ = go(server, make_session(proj, max_steps=3), allow, AgentHooks(confirm_more=no_more))
    assert len(server.requests) == 3 and asked == [3] and result.stopped == "limit"
    # Without a callback it is the same: the limit is a stop, not a silent extension.
    server = Server(*bodies)
    result, _ = go(server, make_session(proj, max_steps=2), allow)
    assert len(server.requests) == 2 and result.stopped == "limit"


def test_step_limit_continue_gives_that_many_more(proj):
    server = Server(
        *[call_step((f"c{i}", "list_dir", {"path": "."})) for i in range(4)], text_step()
    )
    answers = iter([True])
    result, _ = go(
        server,
        make_session(proj, max_steps=2),
        allow,
        AgentHooks(confirm_more=lambda n: next(answers, False)),
    )
    assert len(server.requests) == 4 and result.stopped == "limit"


def test_bad_arguments_unknown_tool_and_path_refusals_never_prompt(proj):
    asked = []

    def approve(request):
        asked.append(request.call.id)
        return Decision.ALLOW

    server = Server(
        call_step(
            ("c1", "read_file", "{not json"),
            ("c2", "nope", {}),
            ("c3", "read_file", {"path": "../outside.txt"}),
        ),
        text_step(),
    )
    result, _ = go(server, make_session(proj), approve)
    assert asked == []
    sent = {m["tool_call_id"]: m["content"] for m in tool_results_in(server.requests[1])}
    assert "not valid JSON" in sent["c1"]
    assert "Unknown tool" in sent["c2"]
    assert "outside" in sent["c3"]
    assert [r.status for r in result.runs] == ["rejected"] * 3


def test_first_request_error_is_raised_later_one_ends_the_loop(proj):
    server = Server(text_step(), status={1: 500})
    with pytest.raises(ProviderError):
        go(server, make_session(proj), allow)
    assert usage.entries() == []
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), status={2: 500})
    result, messages = go(server, make_session(proj), allow)
    assert result.error is not None and result.stopped == "error" and result.steps == 1
    assert len(server.requests) == 2  # no fallback or retry in the loop
    assert messages[-1].results is not None
    assert "provider failed" in result.text


def test_ctrl_c_while_streaming_keeps_partial_text_and_runs_no_tool(proj):
    ran = []

    def approve(request):
        ran.append(1)
        return Decision.ALLOW

    def interrupt(text):
        raise KeyboardInterrupt

    server = Server(call_step(("c1", "read_file", {"path": "a.txt"}), text="Let me look"))
    result, messages = go(server, make_session(proj), approve, AgentHooks(on_text=interrupt))
    assert ran == [] and result.interrupted and result.stopped == "interrupted"
    assert result.text == "Let me look"
    assert [m.role for m in messages] == ["user"]  # the half-made call was dropped


def test_ctrl_c_while_a_tool_runs_cancels_that_call_only(proj):
    def slow(args, ctx):
        raise KeyboardInterrupt

    tool = Tool(
        "slow",
        "s",
        {"type": "object", "properties": {}},
        READ,
        slow,
        lambda a, c: None,
        lambda a: "",
    )
    server = Server(call_step(("c1", "slow", {})), text_step("carried on"))
    result, _ = go(server, make_session(proj, tool), allow)
    sent = tool_results_in(server.requests[1])[0]
    assert sent["content"] == "Cancelled by the user."
    assert result.text == "carried on" and not result.interrupted


def test_ctrl_c_at_the_approval_prompt_means_stop(proj):
    def approve(request):
        raise KeyboardInterrupt

    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), text_step())
    result, _ = go(server, make_session(proj), approve)
    assert result.stopped == "user" and len(server.requests) == 1


def test_long_results_are_truncated_with_a_visible_marker(proj):
    (proj / "big.txt").write_text("x" * (MAX_RESULT_BYTES + 5000), encoding="utf-8")
    server = Server(call_step(("c1", "read_file", {"path": "big.txt"})), text_step())
    go(server, make_session(proj), allow)
    content = tool_results_in(server.requests[1])[0]["content"]
    assert len(content.encode()) <= MAX_RESULT_BYTES
    assert content.startswith("x" * 19_000)
    assert "\n[truncated, 25000 bytes in total, first " in content


def test_total_result_budget_for_the_chat(proj):
    (proj / "big.txt").write_text("y" * 19_000, encoding="utf-8")
    session = make_session(proj)
    n = MAX_TOTAL_RESULT_BYTES // 19_000 + 2
    server = Server(
        *[call_step((f"c{i}", "read_file", {"path": "big.txt"})) for i in range(n)], text_step()
    )
    result, _ = go(
        server,
        session,
        allow,
        AgentHooks(confirm_more=lambda k: True),
    )
    assert session.result_bytes <= MAX_TOTAL_RESULT_BYTES
    last = tool_results_in(server.requests[-1])[-1]["content"]
    assert "reached 200 KB" in last
    assert result.runs[-1].status == "error"


def test_warn_context_and_stream_hooks_run_per_step(proj):
    events = []
    hooks = AgentHooks(
        before_step=lambda s, m: events.append("before"),
        stream_started=lambda n: events.append(f"start{n}"),
        stream_ended=lambda n: events.append(f"end{n}"),
        on_run=lambda r: events.append("run"),
    )
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), text_step())
    go(server, make_session(proj), allow, hooks)
    assert events == ["before", "start1", "end1", "run", "before", "start2", "end2"]


def test_secrets_are_masked_in_what_is_shown_not_in_what_is_read(proj):
    secret = "sk-abcdefghijklmnopqrstuvwxyz123456"
    (proj / secret).write_text("data", encoding="utf-8")
    seen = []
    server = Server(call_step(("c1", "read_file", {"path": secret})), text_step())
    result, _ = go(server, make_session(proj), lambda r: seen.append(r) or Decision.ALLOW)
    assert secret not in seen[0].summary and secret not in seen[0].details
    assert secret not in result.runs[0].summary
    assert tool_results_in(server.requests[1])[0]["content"] == "data"


def test_without_tools_the_request_has_no_tools_key():
    """Existing chats are unchanged: stream_turn sends no `tools`."""
    from kunji.engine import stream_turn

    server = Server(text_step("hi"))
    stream_turn(
        Config.load(), SPEC, "llama", [Message("user", "hello")], transport=server.transport
    )
    assert "tools" not in server.requests[0]


def test_secret_straddling_the_truncation_cut_is_fully_masked(proj):
    secret = "plain-bearer-credential-928674"
    text = "x" * (MAX_RESULT_BYTES - 70) + secret + "y" * 5000
    (proj / "big.txt").write_text(text, encoding="utf-8")
    session = make_session(proj)
    session.secrets.add(secret)
    server = Server(call_step(("c1", "read_file", {"path": "big.txt"})), text_step())
    go(server, session, allow)
    content = tool_results_in(server.requests[1])[0]["content"]
    assert "plain-bearer" not in content and "[truncated" in content


def test_unexpandable_home_path_is_refused_and_chat_continues(proj):
    session = make_session(proj)
    server = Server(
        call_step(("c1", "read_file", {"path": "~no_such_user_kunji/x"})), text_step("ok")
    )
    result, messages = go(server, session, allow)
    assert result.text == "ok"
    assert messages[2].results[0].is_error


def test_empty_final_answer_after_tools_still_ends_with_a_note(proj):
    empty = text_step("", prompt=200, out=3)
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), empty)
    result, messages = go(server, make_session(proj), allow)
    assert "no text" in result.text
    assert result.stopped == "empty"

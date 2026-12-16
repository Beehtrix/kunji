"""Tool use inside a chat session: prompts, screen, /tools, history. The provider is mocked."""

import json

import pytest
from rich.console import Console

import kunji.agent as agent
import kunji.chat_tools as chat_tools
import kunji.engine as engine
from kunji import history, usage
from kunji.agent import Decision
from kunji.chat import ChatSession
from kunji.config import Config
from kunji.providers import ToolCall, ToolResult
from kunji.providers import make_provider as real_make_provider
from tools_helpers import Server, call_step, text_step


@pytest.fixture
def proj(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.txt").write_text("alpha contents", encoding="utf-8")
    monkeypatch.chdir(root)
    return root


def wire(monkeypatch, server):
    """Route the tool loop and plain turns through one scripted server."""
    for module in (agent, engine):
        monkeypatch.setattr(
            module,
            "make_provider",
            lambda spec, **kw: real_make_provider(spec, transport=server.transport),
        )
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    cfg.set("chat.history", True)
    cfg.save()


def session_with_tools(**kw):
    chat = ChatSession(Config.load(), tools=True, **kw)
    return chat


def approvals(monkeypatch, *decisions):
    asked = []
    queue = list(decisions)

    def fake(request, console, ask=None):
        asked.append(request.call.name)
        return queue.pop(0) if queue else Decision.DENY

    monkeypatch.setattr(chat_tools, "ask_approval", fake)
    return asked


def test_tool_turn_in_chat_prints_step_lines_meta_and_saves(proj, monkeypatch, console_at):
    console = console_at(100)
    server = Server(
        call_step(("c1", "read_file", {"path": "a.txt"}), prompt=1000, out=20),
        text_step("It says alpha.", prompt=1500, out=30),
    )
    wire(monkeypatch, server)
    asked = approvals(monkeypatch, Decision.ALLOW)
    chat = session_with_tools()
    assert chat.send("what is in a.txt?")
    text = console.export_text(clear=False)
    assert asked == ["read_file"]
    assert "▸ read_file" in text and "a.txt" in text
    assert "It says alpha." in text
    assert "2 steps · 2.5k in / 50 out" in text
    assert [m.role for m in chat.messages] == ["user", "assistant", "user", "assistant"]
    assert len(usage.entries()) == 2
    saved = json.loads((history.chats_dir() / f"{chat.record.id}.json").read_text("utf-8"))
    kinds = [("calls" in m, "results" in m) for m in saved["messages"]]
    assert kinds == [(False, False), (True, False), (False, True), (False, False)]
    assert saved["messages"][2]["results"][0]["content"] == "alpha contents"


def test_denied_call_shows_in_the_step_line(proj, monkeypatch, console_at):
    console = console_at(100)
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), text_step("ok"))
    wire(monkeypatch, server)
    approvals(monkeypatch, Decision.DENY)
    chat = session_with_tools()
    chat.send("read it")
    text = console.export_text(clear=False)
    assert "✗ read_file" in text and "denied" in text


def test_path_refusal_has_no_prompt_in_chat(proj, monkeypatch, console_at):
    console_at(100)
    (proj / ".env").write_text("K=1", encoding="utf-8")
    server = Server(call_step(("c1", "read_file", {"path": ".env"})), text_step("ok"))
    wire(monkeypatch, server)
    asked = approvals(monkeypatch)
    session_with_tools().send("read .env")
    assert asked == []


def test_step_two_failure_keeps_results_and_does_not_fall_back(proj, monkeypatch, console_at):
    console = console_at(100)
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), b"", status={2: 500})
    wire(monkeypatch, server)
    approvals(monkeypatch, Decision.ALLOW)
    cfg = Config.load()
    cfg.set("fallback", ["ollama:other"])
    cfg.save()
    chat = session_with_tools()
    assert chat.send("go")
    assert len(server.requests) == 2  # no third request with the fallback model
    assert chat.messages[-2].results is not None
    assert chat.messages[-1].role == "assistant" and "provider failed" in chat.messages[-1].content
    assert "boom" in console.export_text(clear=False)


def test_first_request_failure_uses_the_fallback_chain(proj, monkeypatch, console_at):
    console_at(100)
    server = Server(b"", text_step("from fallback"), status={1: 503})
    wire(monkeypatch, server)
    cfg = Config.load()
    cfg.set("fallback", ["ollama:other"])
    cfg.save()
    chat = session_with_tools()
    assert chat.send("hi")
    assert [r["model"] for r in server.requests] == ["llama", "other"]
    assert chat.messages[-1].content == "from fallback"


def test_provider_that_rejects_tools_fails_clearly(proj, monkeypatch, console_at):
    console = console_at(100)
    server = Server(b"", status={1: 400})
    wire(monkeypatch, server)
    chat = session_with_tools()
    assert chat.send("hi") is False
    assert "support tools" in console.export_text(clear=False)
    assert chat.messages == []


def test_toolbar_and_tools_command(proj, monkeypatch, console_at):
    console = console_at(100)
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), text_step())
    wire(monkeypatch, server)
    approvals(monkeypatch, Decision.ALWAYS)
    chat = session_with_tools()
    assert "tools: 2" in chat.toolbar_text(100)
    chat.command("/tools")
    chat.send("read")
    chat.command("/tools")
    chat.command("/tools show")
    text = console.export_text(clear=False)
    assert "asks each time" in text and "always allowed this session" in text
    assert "arguments: {'path': 'a.txt'}" in text and "result: alpha contents" in text
    plain = ChatSession(Config.load())
    assert "tools:" not in plain.toolbar_text(100)
    console.clear()
    plain.command("/tools")
    assert "kunji chat --tools" in console.export_text(clear=False)


def test_tools_enabled_in_config_turns_them_on():
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    assert ChatSession(cfg).tool_session is None
    cfg.set("tools.enabled", True)
    assert ChatSession(cfg).tool_session is not None


def test_undo_and_retry_treat_a_tool_turn_as_one_answer(proj, monkeypatch, console_at):
    console_at(100)
    server = Server(
        call_step(("c1", "read_file", {"path": "a.txt"})),
        text_step("first"),
        call_step(("c2", "read_file", {"path": "a.txt"})),
        text_step("second"),
    )
    wire(monkeypatch, server)
    approvals(monkeypatch, Decision.ALLOW, Decision.ALLOW)
    chat = session_with_tools()
    chat.send("q1")
    assert len(chat.messages) == 4
    chat.command("/retry")
    assert len(chat.messages) == 4 and chat.messages[-1].content == "second"
    assert chat.messages[0].content == "q1"
    chat.command("/undo")
    assert chat.messages == []


def test_resume_restores_tool_messages_and_old_chats_still_load(proj, monkeypatch, console_at):
    console_at(100)
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), text_step("done"))
    wire(monkeypatch, server)
    approvals(monkeypatch, Decision.ALLOW)
    chat = session_with_tools()
    chat.send("q")
    record = history.find(chat.record.id)
    assert record.turns == 1  # the results message is not a question
    resumed = ChatSession(Config.load(), resume=record, tools=True)
    assert resumed.messages[1].calls == [ToolCall("c1", "read_file", {"path": "a.txt"})]
    assert resumed.messages[2].results == [ToolResult("c1", "alpha contents")]
    old = history.new_record("ollama:llama")
    old.messages = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "yo", "meta": {"model": "x"}},
    ]
    assert [m.content for m in ChatSession(Config.load(), resume=old).messages] == ["hi", "yo"]


def test_resume_without_tools_sends_plain_text_not_tool_blocks(proj, monkeypatch, console_at):
    console_at(100)
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), text_step("done"))
    wire(monkeypatch, server)
    approvals(monkeypatch, Decision.ALLOW)
    chat = session_with_tools()
    chat.send("q")
    server.bodies = [text_step("again")]
    server.requests.clear()
    resumed = ChatSession(Config.load(), resume=history.find(chat.record.id))
    resumed.send("and now?")
    body = server.requests[0]
    assert "tools" not in body
    assert all(m["role"] in ("user", "assistant", "system") for m in body["messages"])
    assert any("alpha contents" in str(m["content"]) for m in body["messages"])
    # the saved chat keeps the structured tool messages
    saved = json.loads((history.chats_dir() / f"{chat.record.id}.json").read_text("utf-8"))
    assert saved["messages"][2]["results"][0]["call_id"] == "c1"


def test_bad_saved_tool_fields_do_not_break_resume():
    record = history.new_record("ollama:llama")
    record.messages = [
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": "", "calls": [{"id": "c1", "name": "read_file"}]},
        {"role": "user", "content": "", "results": "garbage"},
        {"role": "assistant", "content": "a", "calls": 5},
        {"role": "assistant", "content": "orphan", "calls": [{"id": "x", "name": "n"}]},
        {"role": "user", "content": "", "results": [{"call_id": "zzz", "content": "c"}]},
    ]
    chat = ChatSession(Config.load(), resume=record)
    for m in chat.messages:  # no half-finished exchange survives
        assert not m.calls and m.results is None
    assert [m.content for m in chat.messages] == ["q", "a", "orphan"]


def test_markdown_export_skips_tool_steps(proj, monkeypatch, console_at):
    console_at(100)
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), text_step("done"))
    wire(monkeypatch, server)
    approvals(monkeypatch, Decision.ALLOW)
    chat = session_with_tools()
    chat.send("q")
    md = history.to_markdown(history.find(chat.record.id))
    assert md.count("## You") == 1 and "alpha contents" not in md and "done" in md


# the approval prompt ----------------------------------------------------------------------
def _request(kind_read=True):
    from kunji.agent import ApprovalRequest
    from kunji.tools import BUILTIN_TOOLS, Tool

    tool = BUILTIN_TOOLS["read_file"]
    if not kind_read:
        tool = Tool(
            tool.name, tool.description, tool.schema, "write", tool.run, tool.check, tool.summary
        )
    return ApprovalRequest(
        tool, ToolCall("c", "read_file", {"path": "a"}), "a", '{\n  "path": "a"\n}', kind_read
    )


def ask_with(*answers):
    queue = list(answers)
    shown = []

    def ask(message, choices, default):
        shown.append(([c.title for c in choices], default))
        return queue.pop(0)

    return ask, shown


@pytest.mark.parametrize(
    "answer,expected",
    [
        ("allow", Decision.ALLOW),
        ("always", Decision.ALWAYS),
        ("deny", Decision.DENY),
        ("stop", Decision.STOP),
        (None, Decision.STOP),  # Esc, Ctrl+C, end of input
    ],
)
def test_approval_choices(answer, expected):
    console = Console(record=True, width=80)
    ask, shown = ask_with(answer)
    assert chat_tools.ask_approval(_request(), console, ask) is expected
    assert shown[0][1] == "deny"  # Deny is the default
    assert (
        shown[0][0][0] == "Allow once" and "Always allow read_file this session" in shown[0][0][1]
    )


def test_approval_offers_always_only_for_read_tools_and_shows_details():
    console = Console(record=True, width=80)
    ask, shown = ask_with("details", "deny")
    assert chat_tools.ask_approval(_request(kind_read=False), console, ask) is Decision.DENY
    assert not any("Always" in t for t in shown[0][0])
    assert '"path": "a"' in console.export_text()


def test_chat_flag_exists():
    import typer

    from kunji.cli import app

    chat = typer.main.get_command(app).commands["chat"]
    flags = {opt for param in chat.params for opt in getattr(param, "opts", ())}
    assert "--tools" in flags


def test_empty_final_answer_after_tools_is_saved(proj, monkeypatch, console_at):
    console_at(100)
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"})), text_step("", out=2))
    wire(monkeypatch, server)
    approvals(monkeypatch, Decision.ALLOW)
    chat = session_with_tools()
    assert chat.send("read it")
    assert chat.record is not None
    saved = json.loads((history.chats_dir() / f"{chat.record.id}.json").read_text("utf-8"))
    assert [("calls" in m, "results" in m) for m in saved["messages"]][1:3] == [
        (True, False),
        (False, True),
    ]


def test_step_limit_after_tools_does_not_trust_the_old_token_count(proj, monkeypatch, console_at):
    console_at(100)
    server = Server(call_step(("c1", "read_file", {"path": "a.txt"}), prompt=1000, out=20))
    wire(monkeypatch, server)
    approvals(monkeypatch, Decision.ALLOW)
    chat = session_with_tools()
    chat.tool_session.max_steps = 1
    monkeypatch.setattr(chat_tools, "confirm_more", lambda n: False)
    assert chat.send("read it")
    assert chat.known_tokens is None
    assert chat.conversation_tokens() > 0

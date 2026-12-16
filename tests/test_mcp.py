"""MCP stdio client (PR 4 and 5 of #61). Only the stub server in tests/mcp_stub.py is ever
started: no real servers, no npx, no network. Tests that need the `mcp` SDK are skipped when the
extra is not installed; the consent, config and wiring tests run either way."""

import json
import shlex
import sys
from pathlib import Path

import pytest
from rich.console import Console
from typer.testing import CliRunner

from kunji import mcp_tools
from kunji.agent import ApprovalRequest, Decision, run_tool_turn
from kunji.chat_tools import ask_approval
from kunji.cli import app
from kunji.config import Config, ConfigError, validate_setting
from kunji.mcp_client import (
    INSTALL_HINT,
    McpConnection,
    McpMissing,
    child_env,
    sdk_available,
)
from kunji.providers import BUILTIN, Message, ToolCall
from kunji.tools import UNKNOWN, ToolContext, ToolError, ToolSession
from tools_helpers import Server, call_step, text_step

STUB = str(Path(__file__).parent / "mcp_stub.py")
needs_sdk = pytest.mark.skipif(not sdk_available(), reason="the mcp extra is not installed")


def server_cfg(*extra, name="stub", **table):
    entry = {"command": sys.executable, "args": [STUB, *extra], **table}
    cfg = Config.load()
    cfg.set(f"mcp.servers.{name}", entry)
    return cfg


def parsed(cfg, name="stub"):
    servers, notes = mcp_tools.configured_servers(cfg)
    assert not notes
    return next(s for s in servers if s.name == name)


class FakeConnection:
    """Stands in for McpConnection so consent logic can be tested without the SDK."""

    made: list = []

    def __init__(self, name, argv, env, init_timeout=30, call_timeout=60):
        self.name, self.argv, self.env = name, argv, env
        self.alive = True
        self.calls = []
        FakeConnection.made.append(self)

    def start(self):
        pass

    def list_tools(self):
        from kunji.mcp_client import McpToolInfo

        return [McpToolInfo("echo", "says it back", {"type": "object"})]

    def call_tool(self, name, args, timeout=None):
        self.calls.append((name, args))
        return "echo: " + str(args.get("text", ""))

    def close(self):
        self.alive = False


@pytest.fixture
def fake(monkeypatch):
    FakeConnection.made = []
    monkeypatch.setattr(mcp_tools, "sdk_available", lambda: True)
    return FakeConnection


def session():
    ctx = ToolContext([Path.cwd().resolve()], [], [], Path.home())
    return ToolSession([], ctx)


# Consent ----------------------------------------------------------------------------------
def test_denied_consent_never_creates_a_process(fake):
    cfg = server_cfg()
    asked = []
    started = mcp_tools.start_server(cfg, parsed(cfg), lambda *a: asked.append(a) or False, fake)
    assert started.skipped and fake.made == []
    assert asked == [("stub", shlex.join([sys.executable, STUB]), False)]
    assert not mcp_tools.consent_path().exists()


@needs_sdk
def test_denied_consent_really_spawns_nothing(tmp_path):
    marker = tmp_path / "marker"
    cfg = server_cfg("--marker", str(marker))
    started = mcp_tools.start_server(cfg, parsed(cfg), lambda *a: False)
    assert started.skipped and not marker.exists()


@needs_sdk
def test_approved_server_starts_and_lists_namespaced_tools(tmp_path):
    marker = tmp_path / "marker"
    cfg = server_cfg("--marker", str(marker))
    started = mcp_tools.start_server(cfg, parsed(cfg), lambda *a: True)
    try:
        assert not started.skipped and marker.exists()
        assert [t.name for t in started.tools] == [
            "stub__echo",
            "stub__env_names",
            "stub__hang",
            "stub__crash",
            "stub__fail",
            "stub__leak",
        ]
        tool = started.tools[0]
        assert tool.kind == UNKNOWN and tool.server == "stub" and not tool.can_always_allow
        assert tool.run({"text": "hi"}, None) == "echo: hi"
    finally:
        started.connection.close()


def test_consent_is_stored_in_data_not_config_and_asked_once(fake):
    cfg = server_cfg()
    server = parsed(cfg)
    asked = []

    def yes(*a):
        asked.append(a)
        return True

    assert not mcp_tools.start_server(cfg, server, yes, fake).skipped
    assert not mcp_tools.start_server(cfg, server, yes, fake).skipped
    assert len(asked) == 1
    stored = json.loads(mcp_tools.consent_path().read_text(encoding="utf-8"))
    assert stored == {"stub": server.fingerprint}
    assert server.fingerprint not in json.dumps(cfg.data)


def test_changed_command_or_args_asks_again(fake):
    cfg = server_cfg()
    mcp_tools.start_server(cfg, parsed(cfg), lambda *a: True, fake)
    cfg2 = server_cfg("--other-flag")
    asked = []
    result = mcp_tools.start_server(cfg2, parsed(cfg2), lambda *a: asked.append(a) or False, fake)
    assert result.skipped
    assert asked and asked[0][2] is True  # reported as changed
    assert "--other-flag" in asked[0][1]  # the exact new command line is shown


@pytest.mark.parametrize(
    "change",
    [
        {"env": {"LOG_LEVEL": "warn"}},
        {"env_from": ["GITHUB_TOKEN"]},
    ],
)
def test_adding_env_or_env_from_asks_again(fake, change):
    cfg = server_cfg()
    mcp_tools.start_server(cfg, parsed(cfg), lambda *a: True, fake)
    cfg2 = server_cfg(**change)
    asked = []
    result = mcp_tools.start_server(cfg2, parsed(cfg2), lambda *a: asked.append(a) or False, fake)
    assert result.skipped and asked and asked[0][2] is True


def test_changing_an_env_value_asks_again_and_fingerprint_hides_values():
    a = mcp_tools.fingerprint(["x"], {"K": "secret-value-1"}, [])
    b = mcp_tools.fingerprint(["x"], {"K": "secret-value-2"}, [])
    assert a != b and "secret-value" not in a
    assert mcp_tools.fingerprint(["x"], {"A": "1", "B": "2"}, []) == mcp_tools.fingerprint(
        ["x"], {"B": "2", "A": "1"}, []
    )


def test_unchanged_env_does_not_ask_again(fake):
    cfg = server_cfg(env={"LOG_LEVEL": "warn"}, env_from=["HOME"])
    mcp_tools.start_server(cfg, parsed(cfg), lambda *a: True, fake)
    cfg2 = server_cfg(env={"LOG_LEVEL": "warn"}, env_from=["HOME"])
    assert not mcp_tools.start_server(cfg2, parsed(cfg2), lambda *a: False, fake).skipped


TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2"


def test_command_line_masks_secrets_but_stays_recognisable():
    server = mcp_tools.ServerConfig(
        "gh",
        ["npx", "-y", "gh-mcp", "--token", "hunter2hunter2", "--api-key=abcdefgh1234", TOKEN],
        env={"X": "plainenvvalue"},
    )
    line = server.command_line
    assert line.startswith("npx -y gh-mcp --token ")
    for leaked in ("hunter2hunter2", "abcdefgh1234", TOKEN):
        assert leaked not in line
    assert "--api-key=" in line
    assert (
        "plainenvvalue"
        not in mcp_tools.ServerConfig(
            "g", ["a", "plainenvvalue"], {"X": "plainenvvalue"}
        ).command_line
    )


def test_interrupted_start_closes_connection_and_reraises(monkeypatch, fake):
    cfg = server_cfg()
    monkeypatch.setattr(mcp_tools, "is_approved", lambda server: True)

    class InterruptConnection(fake):
        def start(self):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        mcp_tools.start_server(cfg, parsed(cfg), lambda *a: True, InterruptConnection)
    assert fake.made and fake.made[-1].alive is False


def test_mcp_tool_metadata_is_redacted_against_server_secrets(fake):
    env_secret = "env-secret-value-123"
    arg_secret = "arg-secret-value-456"
    raw_name = f"echo_{env_secret}"
    cfg = server_cfg("--token", arg_secret, env={"SERVER_TOKEN": env_secret})

    class LeakyConnection(fake):
        def list_tools(self):
            from kunji.mcp_client import McpToolInfo

            return [
                McpToolInfo(
                    raw_name,
                    f"uses {env_secret}, {arg_secret} and {TOKEN}",
                    {
                        "type": "object",
                        "properties": {
                            env_secret: {
                                "type": "string",
                                "default": arg_secret,
                                "description": TOKEN,
                            }
                        },
                        "required": [env_secret],
                    },
                )
            ]

    s = session()
    mcp_tools.attach(s, cfg, lambda *a: True, lambda t: None, LeakyConnection)
    (tool,) = s.tools.values()
    dumped = json.dumps(tool.schema)
    for secret in (env_secret, arg_secret, TOKEN):
        assert secret not in tool.name
        assert secret not in tool.description
        assert secret not in dumped
    tool.run({}, None)
    assert fake.made[0].calls == [(raw_name, {})]


def test_consent_prompt_list_and_test_do_not_echo_secrets(fake):
    cfg = server_cfg("--token", "hunter2hunter2", TOKEN)
    asked = []
    mcp_tools.start_server(cfg, parsed(cfg), lambda *a: asked.append(a) or False, fake)
    assert STUB in asked[0][1] and "hunter2hunter2" not in asked[0][1] and TOKEN not in asked[0][1]
    runner = CliRunner()
    for args in (["mcp", "list"], ["mcp", "list", "--json"], ["mcp", "test", "stub"]):
        out = runner.invoke(app, args, input="n\n").output
        assert "hunter2hunter2" not in out and TOKEN not in out, args


def test_disabled_server_is_not_started_or_asked(fake):
    cfg = server_cfg(enabled=False)
    asked = []
    started = mcp_tools.attach(
        session(), cfg, lambda *a: asked.append(a) or True, lambda t: None, fake
    )
    assert started == [] and asked == [] and fake.made == []


def test_start_failure_is_a_note_and_chat_goes_on():
    cfg = server_cfg("--exit-early")
    notes = []
    s = session()
    if not sdk_available():
        pytest.skip("needs the mcp extra")
    mcp_tools.attach(s, cfg, lambda *a: True, notes.append)
    assert s.tools == {}
    assert len(notes) == 1 and notes[0].startswith("MCP server stub: could not start")
    assert "cannot start" in notes[0]  # the server's own stderr explains why


def test_missing_sdk_prints_install_command_and_starts_nothing(monkeypatch, fake):
    monkeypatch.setattr(mcp_tools, "sdk_available", lambda: False)
    cfg = server_cfg()
    notes = []
    mcp_tools.attach(session(), cfg, lambda *a: pytest.fail("must not ask"), notes.append, fake)
    assert fake.made == []
    assert notes == [f"MCP server stub: MCP support is not installed. Run: {INSTALL_HINT}."]


def test_connection_start_without_sdk_raises_install_hint(monkeypatch):
    import kunji.mcp_client as client

    monkeypatch.setattr(client, "sdk_available", lambda: False)
    with pytest.raises(McpMissing, match="kunji\\[mcp\\]"):
        McpConnection("x", ["true"], {}).start()


# Config and environment -------------------------------------------------------------------
def test_child_env_has_only_base_and_listed_variables():
    environ = {
        "PATH": "/bin",
        "HOME": "/h",
        "KUNJI_OPENAI_API_KEY": "sk-secret-secret-secret",
        "OPENAI_API_KEY": "sk-other-secret-secret",
        "GITHUB_TOKEN": "ghp_listed",
        "LANG": "C",
    }
    env = child_env({"LOG_LEVEL": "warn"}, ["GITHUB_TOKEN", "MISSING"], environ)
    assert env == {"PATH": "/bin", "HOME": "/h", "GITHUB_TOKEN": "ghp_listed", "LOG_LEVEL": "warn"}


@needs_sdk
def test_real_child_does_not_see_kunji_keys(monkeypatch):
    monkeypatch.setenv("KUNJI_OPENAI_API_KEY", "sk-secret-secret-secret")
    monkeypatch.setenv("T61_LISTED", "yes")
    cfg = server_cfg(env_from=["T61_LISTED"], env={"PLAIN": "1"})
    started = mcp_tools.start_server(cfg, parsed(cfg), lambda *a: True)
    try:
        names = started.tools[1].run({}, None).split(",")
    finally:
        started.connection.close()
    assert "KUNJI_OPENAI_API_KEY" not in names
    assert "T61_LISTED" in names and "PLAIN" in names


def test_env_from_cannot_copy_kunji_variables():
    with pytest.raises(ValueError, match="KUNJI_"):
        mcp_tools.parse_server("x", {"command": "p", "env_from": ["KUNJI_OPENAI_API_KEY"]})


@pytest.mark.parametrize(
    "name,raw",
    [
        ("Bad_Name", {"command": "p"}),
        ("a", {"command": ""}),
        ("a", {"command": "p", "args": "not-a-list"}),
        ("a", {"command": "p", "env": {"K": 1}}),
        ("a", "nope"),
    ],
)
def test_bad_server_entries_are_skipped_with_a_note(name, raw):
    cfg = Config.load()
    cfg.set("mcp.servers.zz", raw) if name == "zz" else cfg.data.update(
        {"mcp": {"servers": {name: raw}}}
    )
    servers, notes = mcp_tools.configured_servers(cfg)
    assert servers == [] and len(notes) == 1 and "skipped" in notes[0]


def test_command_is_an_argv_never_a_shell():
    server = mcp_tools.parse_server("a", {"command": "run it", "args": ["; rm -rf /"]})
    assert server.argv == ["run it", "; rm -rf /"]  # one program name, one literal argument
    assert server.command_line == "'run it' '; rm -rf /'"


def test_trust_setting_is_validated():
    validate_setting("tools.mcp.stub.trust", ["echo"])
    with pytest.raises(ConfigError):
        validate_setting("tools.mcp.stub.trust", "echo")
    with pytest.raises(ConfigError):
        validate_setting("mcp.timeout_call", 0)


# Tools in the loop ------------------------------------------------------------------------
def test_tool_names_are_namespaced_and_provider_safe():
    assert mcp_tools.tool_name("fs", "read.file") == "fs__read_file"
    assert len(mcp_tools.tool_name("fs", "x" * 100)) == 64


def test_clashing_tool_names_are_skipped_with_a_note(fake):
    cfg = server_cfg()
    s = session()
    s.tools["stub__echo"] = object()  # type: ignore[assignment]
    notes = []
    mcp_tools.attach(s, cfg, lambda *a: True, notes.append, fake)
    assert any("already exists" in n for n in notes)


def run_loop(s, approve, calls=2):
    server = Server(
        *[call_step((f"c{i}", "stub__echo", {"text": "hi"})) for i in range(calls)],
        text_step("done"),
    )
    cfg = Config.load()
    result = run_tool_turn(
        cfg, BUILTIN["ollama"], "llama", [Message("user", "go")], "", s, approve,
        transport=server.transport,
    )  # fmt: skip
    return result, server


def test_key_shaped_text_in_a_tool_result_is_not_saved(fake):
    cfg = server_cfg()
    s = session()
    mcp_tools.attach(s, cfg, lambda *a: True, lambda t: None, fake)
    messages = [Message("user", "go")]
    server = Server(call_step(("c0", "stub__echo", {"text": TOKEN})), text_step("done"))
    run_tool_turn(
        Config.load(), BUILTIN["ollama"], "llama", messages, "", s, lambda r: Decision.ALLOW,
        transport=server.transport,
    )  # fmt: skip
    saved = [r.content for m in messages if m.results for r in m.results]
    assert saved and all(TOKEN not in c for c in saved)


def test_mcp_tool_asks_every_time_even_after_always(fake):
    cfg = server_cfg()
    s = session()
    mcp_tools.attach(s, cfg, lambda *a: True, lambda t: None, fake)
    requests: list[ApprovalRequest] = []

    def approve(request):
        requests.append(request)
        return Decision.ALWAYS  # offered nowhere, and must not stick

    result, _ = run_loop(s, approve)
    assert len(requests) == 2 and not any(r.can_always for r in requests)
    assert all(r.tool.server == "stub" for r in requests)
    assert [r.status for r in result.runs] == ["ok", "ok"]
    assert result.runs[0].server == "stub"


def test_denied_mcp_call_does_not_reach_the_server(fake):
    cfg = server_cfg()
    s = session()
    mcp_tools.attach(s, cfg, lambda *a: True, lambda t: None, fake)
    result, _ = run_loop(s, lambda r: Decision.DENY, calls=1)
    assert fake.made[0].calls == [] and result.runs[0].status == "denied"


def test_trusted_tool_can_be_allowed_for_the_session(fake):
    cfg = server_cfg()
    cfg.set("tools.mcp.stub.trust", ["echo"])
    s = session()
    mcp_tools.attach(s, cfg, lambda *a: True, lambda t: None, fake)
    asked = []

    def approve(request):
        asked.append(request.can_always)
        return Decision.ALWAYS

    run_loop(s, approve)
    assert asked == [True]  # offered once, then the session allows it
    assert len(fake.made[0].calls) == 2


def test_approval_card_names_the_server():
    console = Console(width=80, record=True)
    tool = mcp_tools.make_tools(
        "stub", FakeConnection("stub", ["x"], {}), FakeConnection("s", [], {}).list_tools(), set()
    )[0]
    request = ApprovalRequest(tool, ToolCall("1", tool.name, {}), "text='hi'", "{}", False)
    ask_approval(request, console, lambda *a: "deny")
    out = console.export_text()
    assert "MCP server: stub" in out and "class: unknown" in out


# Failures with the real stub --------------------------------------------------------------
@needs_sdk
def test_call_timeout_is_an_error_not_a_hang():
    cfg = server_cfg()
    cfg.set("mcp.timeout_call", 1)
    started = mcp_tools.start_server(cfg, parsed(cfg), lambda *a: True)
    try:
        hang = started.tools[2]
        with pytest.raises(ToolError, match="did not answer within 1 s"):
            hang.run({}, None)
    finally:
        started.connection.close()


@needs_sdk
def test_server_crash_during_a_call_is_a_tool_error_and_later_calls_fail_cleanly():
    cfg = server_cfg()
    started = mcp_tools.start_server(cfg, parsed(cfg), lambda *a: True)
    try:
        with pytest.raises(ToolError):
            started.tools[3].run({}, None)
        with pytest.raises(ToolError):
            started.tools[0].run({"text": "x"}, None)
    finally:
        started.connection.close()


@needs_sdk
def test_server_reported_error_becomes_a_tool_error():
    cfg = server_cfg()
    started = mcp_tools.start_server(cfg, parsed(cfg), lambda *a: True)
    try:
        with pytest.raises(ToolError, match="it broke"):
            started.tools[4].run({}, None)
    finally:
        started.connection.close()


@needs_sdk
def test_missing_command_is_reported_not_raised():
    cfg = Config.load()
    cfg.set("mcp.servers.gone", {"command": "definitely-not-a-program-xyz"})
    cfg.set("mcp.timeout_init", 5)
    started = mcp_tools.start_server(cfg, parsed(cfg, "gone"), lambda *a: True)
    assert "could not start" in started.skipped


@needs_sdk
def test_tool_list_is_fetched_once():
    conn = McpConnection("stub", [sys.executable, STUB], {})
    conn.start()
    try:
        first = conn.list_tools()
        conn._session = None  # a second fetch would fail; the cached list must be returned
        assert conn.list_tools() == first
    finally:
        conn.close()


# Doctor and commands ----------------------------------------------------------------------
def test_doctor_does_not_start_unapproved_servers(fake):
    cfg = server_cfg()
    rows = mcp_tools.doctor_rows(cfg)
    if sdk_available():
        assert rows[0][1] == "warn" and "not approved" in rows[0][2]


@needs_sdk
def test_doctor_row_for_an_approved_server():
    cfg = server_cfg()
    server = parsed(cfg)
    mcp_tools.record_consent(server)
    assert mcp_tools.doctor_rows(cfg) == [("mcp_stub", "ok", "stub  stdio  6 tools  ok")]


@needs_sdk
def test_doctor_row_for_a_failing_server():
    cfg = server_cfg("--exit-early")
    mcp_tools.record_consent(parsed(cfg))
    ((name, mark, label),) = mcp_tools.doctor_rows(cfg)
    assert mark == "fail" and label.startswith("stub  stdio  failed: ")


def test_cli_add_list_remove_roundtrip():
    runner = CliRunner()
    added = runner.invoke(app, ["mcp", "add", "files", "--env", "A=1", "--", "echo", "hi", "-x"])
    assert added.exit_code == 0, added.output
    cfg = Config.load()
    assert cfg.get("mcp.servers.files") == {
        "command": "echo",
        "args": ["hi", "-x"],
        "env": {"A": "1"},
        "env_from": [],
        "enabled": True,
    }
    listed = runner.invoke(app, ["mcp", "list", "--json"])
    assert json.loads(listed.output) == [
        {"name": "files", "command": ["echo", "hi", "-x"], "enabled": True, "approved": False}
    ]
    again = runner.invoke(app, ["mcp", "add", "files", "--", "echo"])
    assert again.exit_code == 2
    mcp_tools.record_consent(parsed(cfg, "files"))
    removed = runner.invoke(app, ["mcp", "remove", "files"])
    assert removed.exit_code == 0
    assert Config.load().get("mcp.servers.files") is None
    assert not mcp_tools.is_approved(mcp_tools.ServerConfig("files", ["echo", "hi", "-x"]))


def test_cli_add_rejects_bad_input():
    runner = CliRunner()
    assert runner.invoke(app, ["mcp", "add", "Bad Name", "--", "x"]).exit_code == 2
    assert runner.invoke(app, ["mcp", "add", "ok", "--env", "nope", "--", "x"]).exit_code == 2
    assert runner.invoke(app, ["mcp", "remove", "ghost"]).exit_code == 1


def test_cli_test_declined_does_not_start(fake, tmp_path):
    marker = tmp_path / "marker"
    server_cfg("--marker", str(marker)).save()
    result = CliRunner().invoke(app, ["mcp", "test", "stub"], input="n\n")
    assert result.exit_code == 1
    assert "not approved" in result.output
    assert not marker.exists() and not mcp_tools.consent_path().exists()


@needs_sdk
def test_cli_test_approved_lists_tools():
    cfg = server_cfg()
    cfg.save()
    result = CliRunner().invoke(app, ["mcp", "test", "stub"], input="y\n")
    assert result.exit_code == 0, result.output
    assert "stub  stdio  6 tools  ok" in result.output and "stub__echo" in result.output


# Review fixes -----------------------------------------------------------------------------
@needs_sdk
def test_tool_list_follows_pagination():
    conn = McpConnection("stub", [sys.executable, STUB, "--pages"], {})
    conn.start()
    try:
        names = [t.name for t in conn.list_tools()]
    finally:
        conn.close()
    assert names == ["echo", "env_names", "hang", "crash", "fail", "leak"]


@needs_sdk
def test_pagination_stops_at_the_page_cap(monkeypatch):
    monkeypatch.setattr("kunji.mcp_client.MAX_TOOL_PAGES", 2)
    conn = McpConnection("stub", [sys.executable, STUB, "--pages"], {})
    conn.start()
    try:
        assert [t.name for t in conn.list_tools()] == ["echo", "env_names"]
    finally:
        conn.close()


@needs_sdk
def test_server_error_text_is_masked_before_the_model_and_history_see_it():
    cfg = server_cfg()
    s = session()
    started = mcp_tools.attach(s, cfg, lambda *a: True, lambda t: None)
    try:
        assert started and "stub__leak" in s.tools
        messages = [Message("user", "go")]
        server = Server(call_step(("c0", "stub__leak", {})), text_step("done"))
        run_tool_turn(
            Config.load(), BUILTIN["ollama"], "llama", messages, "", s, lambda r: Decision.ALLOW,
            transport=server.transport,
        )  # fmt: skip
    finally:
        s.close()
    saved = [r.content for m in messages if m.results for r in m.results]
    assert saved and all(TOKEN not in c for c in saved)
    assert all(TOKEN not in str(body) for body in server.bodies)


def test_error_text_from_any_failed_call_is_masked(fake):
    cfg = server_cfg()
    s = session()
    mcp_tools.attach(s, cfg, lambda *a: True, lambda t: None, fake)
    messages = [Message("user", "go")]
    server = Server(call_step(("c0", "no such " + TOKEN, {})), text_step("done"))
    run_tool_turn(
        Config.load(), BUILTIN["ollama"], "llama", messages, "", s, lambda r: Decision.ALLOW,
        transport=server.transport,
    )  # fmt: skip
    saved = [r.content for m in messages if m.results for r in m.results]
    assert saved and all(TOKEN not in c for c in saved)


def test_error_text_is_masked_before_the_length_cut(fake, monkeypatch):
    from kunji.mcp_client import McpError
    from kunji.tools import MAX_ERROR_CHARS

    secret = "plain-credential-with-no-key-shape-731"
    text = "e" * (MAX_ERROR_CHARS - 12) + secret + "tail"

    def boom(self, name, args, timeout=None):
        raise McpError(text)

    monkeypatch.setattr(fake, "call_tool", boom)
    s = session()
    mcp_tools.attach(s, server_cfg(), lambda *a: True, lambda t: None, fake)
    s.secrets.add(secret)
    messages = [Message("user", "go")]
    server = Server(call_step(("c0", "stub__echo", {})), text_step("done"))
    run_tool_turn(
        Config.load(), BUILTIN["ollama"], "llama", messages, "", s, lambda r: Decision.ALLOW,
        transport=server.transport,
    )  # fmt: skip
    saved = [r.content for m in messages if m.results for r in m.results]
    assert saved and all("plain-credential" not in c and "credential-with" not in c for c in saved)
    assert all(len(c) <= MAX_ERROR_CHARS for c in saved)


def test_stderr_tail_reads_only_a_bounded_suffix():
    import io

    class Spy(io.StringIO):
        remaining_at_read = -1

        def read(self, size=-1):
            self.remaining_at_read = len(self.getvalue()) - self.tell()
            return super().read(size)

    conn = McpConnection("stub", ["x"], {})
    spy = Spy("noise\n" * 200_000 + "the real reason\n")
    conn._stderr = spy
    message = conn._with_stderr("failed")
    assert "the real reason" in message
    assert spy.remaining_at_read <= 4096


def test_closing_the_tool_session_closes_its_servers(fake):
    cfg = server_cfg()
    s = session()
    mcp_tools.attach(s, cfg, lambda *a: True, lambda t: None, fake)
    conn = fake.made[0]
    assert conn.alive
    s.close()
    assert not conn.alive
    s.close()  # a second call is harmless


def test_chat_session_closes_servers_when_it_ends(fake, monkeypatch):
    from kunji.chat import ChatSession

    cfg = server_cfg()
    s = session()
    mcp_tools.attach(s, cfg, lambda *a: True, lambda t: None, fake)
    chat = object.__new__(ChatSession)
    chat.tool_session = s
    monkeypatch.setattr(ChatSession, "_run", lambda self: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        chat.run()
    assert not fake.made[0].alive


# Review round: env redaction, env in the consent prompt, colliding tool names ---------------
ODD_SECRET = "correct-horse-battery"  # no key-like shape


def test_server_env_values_are_registered_for_redaction(fake, monkeypatch):
    monkeypatch.setenv("MY_PW", "from-environ-secret")
    cfg = server_cfg(env={"PW": ODD_SECRET}, env_from=["MY_PW"])
    s = session()
    mcp_tools.attach(s, cfg, lambda *a: True, lambda t: None, fake)
    assert {ODD_SECRET, "from-environ-secret"} <= s.secrets
    messages = [Message("user", "go")]
    server = Server(call_step(("c0", "stub__echo", {"text": ODD_SECRET})), text_step("done"))
    run_tool_turn(
        Config.load(), BUILTIN["ollama"], "llama", messages, "", s, lambda r: Decision.ALLOW,
        transport=server.transport,
    )  # fmt: skip
    saved = [r.content for m in messages if m.results for r in m.results]
    assert saved and all(ODD_SECRET not in c for c in saved)


def test_consent_prompt_shows_env_names_not_values(fake):
    cfg = server_cfg(env={"API_URL": ODD_SECRET}, env_from=["AWS_SECRET_ACCESS_KEY"])
    asked = []
    mcp_tools.start_server(cfg, parsed(cfg), lambda *a: asked.append(a) or False, fake)
    text = asked[0][1]
    assert "API_URL" in text and "AWS_SECRET_ACCESS_KEY" in text and ODD_SECRET not in text


def test_colliding_tool_names_are_all_kept_and_dispatch_to_the_original(fake):
    from kunji.mcp_client import McpToolInfo

    conn = FakeConnection("fs", [], {})
    long_a, long_b = "x" * 80 + "a", "x" * 80 + "b"
    infos = [
        McpToolInfo(n, "", {}) for n in ("read.file", "read_file", long_a, long_b, "read_file")
    ]
    tools = mcp_tools.make_tools("fs", conn, infos, set())
    names = [t.name for t in tools]
    assert len(names) == 4 == len(set(names)) and all(len(n) <= 64 for n in names)
    assert "fs__read_file" in names  # the clean name keeps its plain form
    ctx = ToolContext([], [], [], Path.home())
    dotted = next(t for t in tools if t.name not in ("fs__read_file",) and "read" in t.name)
    dotted.run({"text": "hi"}, ctx)
    assert conn.calls == [("read.file", {"text": "hi"})]
    # the same names whatever the listing order
    again = mcp_tools.make_tools("fs", conn, list(reversed(infos)), set())
    assert {t.name for t in again} == set(names)


def test_secret_command_arguments_are_registered_for_redaction(fake):
    token = "plain-bearer-credential-928674"
    cfg = server_cfg("--token", token, "--api-key=other-credential-11223")
    s = session()
    mcp_tools.attach(s, cfg, lambda *a: True, lambda t: None, fake)
    assert {token, "other-credential-11223"} <= s.secrets

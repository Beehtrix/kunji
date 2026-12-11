"""`kunji do`: the confirm card, and the guarantee that nothing runs without an explicit Run."""

import json
import re
import sys
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from kunji import history, shell, shellrun
from kunji.cli import app
from kunji.config import Config

SRC = Path(__file__).resolve().parent.parent / "src" / "kunji"


def sse(text: str) -> bytes:
    chunks = [{"choices": [{"delta": {"content": text}}]}]
    lines = [f"data: {json.dumps(c)}\n" for c in chunks] + ["data: [DONE]\n"]
    return "\n".join(lines).encode()


def reply(command="ls -la", risk=("read-only",), explanation="list files"):
    return json.dumps({"command": command, "explanation": explanation, "risk": list(risk)})


def transport(text):
    return httpx.MockTransport(lambda r: httpx.Response(200, content=sse(text)))


@pytest.fixture
def cfg():
    c = Config.load()
    c.set("default_model", "ollama:llama")
    return c


@pytest.fixture
def executed(monkeypatch):
    """Replace the only process starter with a recorder. Nothing here ever starts a process."""
    calls = []

    def fake(command, shell_name, **kw):
        calls.append((command, shell_name))
        return shellrun.RunResult(0, 0.1)

    monkeypatch.setattr(shellrun, "execute", fake)
    return calls


def answers(monkeypatch, *actions, word="run"):
    queue = list(actions)
    monkeypatch.setattr(shell, "ask_action", lambda high: queue.pop(0) if queue else None)
    monkeypatch.setattr(shell, "ask_word", lambda: word)
    return queue


def do(cfg, request="list files", text=None, dry_run=False, no_history=True, **kw):
    return shell.run_do(
        cfg,
        request,
        model=None,
        shell_name="bash",
        dry_run=dry_run,
        no_history=no_history,
        transport=transport(text if text is not None else reply()),
        **kw,
    )


@pytest.mark.parametrize("action", ["cancel", None])
def test_cancel_and_escape_never_run(cfg, executed, monkeypatch, action):
    answers(monkeypatch, action)
    assert do(cfg) == 1
    assert executed == []


def test_keyboard_interrupt_and_eof_in_the_card_never_run(cfg, executed, monkeypatch):
    for exc in (KeyboardInterrupt, EOFError):

        def boom(high, exc=exc):
            raise exc

        monkeypatch.setattr(shell, "ask_action", boom)
        assert do(cfg) == 1
    assert executed == []


def test_dry_run_never_asks_and_never_runs(cfg, executed, monkeypatch, console_at):
    console = console_at(100)

    def no_ask(high):
        raise AssertionError("dry run must not show Run")

    monkeypatch.setattr(shell, "ask_action", no_ask)
    assert do(cfg, dry_run=True) == 0
    out = console.export_text()
    assert "ls -la" in out and "nothing was run" in out
    assert executed == []


@pytest.mark.parametrize("text", ["use ls", "{bad", '{"command": "a\\nb"}', ""])
def test_unusable_reply_shows_text_and_never_runs(cfg, executed, monkeypatch, text):
    def no_ask(high):
        raise AssertionError("no card for a bad reply")

    monkeypatch.setattr(shell, "ask_action", no_ask)
    assert do(cfg, text=text) == 1
    assert executed == []


def test_run_executes_exactly_the_shown_command(cfg, executed, monkeypatch, console_at):
    console = console_at(100)
    answers(monkeypatch, "run")
    assert do(cfg, text=reply("ls -la '/tmp/a b'")) == 0
    assert executed == [("ls -la '/tmp/a b'", "bash")]
    assert "ls -la '/tmp/a b'" in console.export_text()


def test_exit_code_of_the_command_is_returned(cfg, monkeypatch):
    monkeypatch.setattr(shellrun, "execute", lambda c, s, **kw: shellrun.RunResult(3, 0.5))
    answers(monkeypatch, "run")
    assert do(cfg) == 3


def test_high_risk_needs_the_word_run(cfg, executed, monkeypatch):
    seen = []
    queue = ["run", "run"]
    monkeypatch.setattr(shell, "ask_action", lambda high: (seen.append(high), queue.pop(0))[1])
    monkeypatch.setattr(shell, "ask_word", lambda: "y")
    assert do(cfg, text=reply("rm -rf ~", risk=["read-only"])) == 1
    assert executed == [] and seen == [True]
    monkeypatch.setattr(shell, "ask_word", lambda: "run")
    assert do(cfg, text=reply("rm -rf ~", risk=["read-only"])) == 0
    assert executed == [("rm -rf ~", "bash")]


def test_high_risk_word_prompt_eof_cancels(cfg, executed, monkeypatch):
    monkeypatch.setattr(shell, "ask_action", lambda high: "run")

    def eof():
        raise EOFError

    monkeypatch.setattr(shell, "ask_word", eof)
    assert do(cfg, text=reply("rm -rf ~")) == 1
    assert executed == []


def test_card_shows_local_labels_even_if_model_says_read_only(
    cfg, executed, monkeypatch, console_at
):
    console = console_at(100)
    answers(monkeypatch, "cancel")
    do(cfg, text=reply("rm -rf ~", risk=["read-only"]))
    out = console.export_text()
    assert "destructive" in out and "bash" in out


def test_edit_reassesses_and_needs_another_run(cfg, executed, monkeypatch, console_at):
    console = console_at(100)
    monkeypatch.setattr("kunji.editor.edit_text", lambda text, original=None: "rm -rf ~")
    answers(monkeypatch, "edit", "cancel")
    assert do(cfg) == 1
    assert executed == []
    assert "destructive" in console.export_text()


def test_edit_then_run_runs_the_edited_text(cfg, executed, monkeypatch):
    monkeypatch.setattr("kunji.editor.edit_text", lambda text, original=None: "ls -R")
    answers(monkeypatch, "edit", "run")
    assert do(cfg) == 0
    assert executed == [("ls -R", "bash")]


@pytest.mark.parametrize("edited", [None, "a\nb"])
def test_edit_unchanged_or_multiline_does_not_run(cfg, executed, monkeypatch, edited):
    monkeypatch.setattr("kunji.editor.edit_text", lambda text, original=None: edited)
    answers(monkeypatch, "edit", "cancel")
    assert do(cfg) == 1
    assert executed == []


def test_blocked_budget_sends_nothing_and_runs_nothing(cfg, executed, monkeypatch):
    cfg.set("budget.daily.all", 0.0000001)
    from kunji import usage

    usage.record("ollama", "llama", 1, 1, 1.0, False)
    sent = []

    def handler(request):
        sent.append(request)
        return httpx.Response(200, content=sse(reply()))

    answers(monkeypatch, "run")
    code = shell.run_do(
        cfg, "x", model=None, shell_name="bash", dry_run=False, no_history=True,
        transport=httpx.MockTransport(handler),
    )  # fmt: skip
    assert code == 1 and sent == [] and executed == []


def test_request_sent_has_shell_but_no_env_or_keys(cfg, executed, monkeypatch):
    monkeypatch.setenv("KUNJI_OLLAMA_API_KEY", "sekret-value")
    bodies = []

    def handler(request):
        bodies.append(request.content.decode())
        return httpx.Response(200, content=sse(reply()))

    answers(monkeypatch, "cancel")
    shell.run_do(
        cfg, "list files", model=None, shell_name="bash", dry_run=False, no_history=True,
        transport=httpx.MockTransport(handler),
    )  # fmt: skip
    assert "sekret-value" not in bodies[0] and "bash" in bodies[0]


def test_provider_replies_plain_fenced_and_text(cfg, executed, monkeypatch):
    answers(monkeypatch, "run")
    fenced = "```json\n" + reply("pwd") + "\n```"
    assert do(cfg, text=fenced) == 0
    assert executed == [("pwd", "bash")]


def test_history_records_request_command_and_choice_but_no_output(cfg, executed, monkeypatch):
    answers(monkeypatch, "run")
    assert do(cfg, request="list files", no_history=False) == 0
    (record,) = history.list_all()
    assert record.title.startswith("do: list files")
    blob = json.dumps(record.messages)
    assert "ls -la" in blob and "exit 0" in blob


def test_no_history_flag_and_config_are_respected(cfg, executed, monkeypatch):
    answers(monkeypatch, "cancel")
    do(cfg, no_history=True)
    assert history.list_all() == []
    cfg.set("chat.history", False)
    do(cfg, no_history=False)
    assert history.list_all() == []


# The CLI --------------------------------------------------------------------------------

runner = CliRunner()


def test_cli_refuses_without_a_terminal_even_for_dry_run(executed):
    for args in (["do", "list files"], ["do", "--dry-run", "list files"]):
        result = runner.invoke(app, args)
        assert result.exit_code == 2
        assert "interactive terminal" in result.output
    assert executed == []


@pytest.mark.parametrize("flag", ["--yes", "-y", "--run", "--force"])
def test_cli_has_no_bypass_flag(flag):
    result = runner.invoke(app, ["do", flag, "list files"])
    assert result.exit_code == 2
    assert "No such option" in result.output


def test_do_help_mentions_confirmation():
    result = runner.invoke(app, ["do", "--help"])
    assert result.exit_code == 0
    # Rich colours the help on CI, which splits "--dry-run" into styled runs.
    plain = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    assert "--dry-run" in plain and "--shell" in plain


def test_environment_and_config_cannot_skip_the_card(cfg, executed, monkeypatch):
    for var in ("KUNJI_DO_YES", "KUNJI_YES", "KUNJI_RUN", "YES"):
        monkeypatch.setenv(var, "1")
    cfg.set("do.yes", True)
    cfg.set("do.run", True)
    answers(monkeypatch, "cancel")
    assert do(cfg) == 1
    assert executed == []


def test_default_choice_is_cancel(monkeypatch):
    captured = {}

    class Q:
        def unsafe_ask(self):
            return None

    def select(message, choices, **kw):
        captured.update(kw, choices=choices)
        return Q()

    monkeypatch.setattr(shell.questionary, "select", select)
    assert shell.ask_action(False) is None
    default = captured["default"]
    assert getattr(default, "value", default) == "cancel"
    values = [c.value for c in captured["choices"]]
    assert values == ["run", "edit", "cancel"]


def test_only_allowed_modules_start_processes():
    pattern = re.compile(r"\bsubprocess\b|os\.system|os\.popen|os\.exec|os\.spawn|pty\.spawn")
    # prompts.py runs git; vertex.py runs gcloud for its access token
    allowed = {"shellrun.py", "editor.py", "upgrade.py", "prompts.py", "vertex.py"}
    offenders = [
        str(p.relative_to(SRC))
        for p in SRC.rglob("*.py")
        if p.name not in allowed and pattern.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == [], offenders


# Real subprocess: the only test that starts one, with a harmless interpreter snippet --------


@pytest.mark.parametrize("code", [0, 3])
def test_execute_returns_the_exit_code(code):
    py = sys.executable
    result = shellrun.execute_argv([py, "-c", f"import sys; sys.exit({code})"])
    assert result.returncode == code and result.seconds >= 0


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")
def test_execute_reports_signal_death():
    code = "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"
    result = shellrun.execute_argv([sys.executable, "-c", code])
    assert result.returncode < 0
    assert "signal" in shellrun.describe(result, "bash")


def test_describe_exit_codes():
    assert shellrun.describe(shellrun.RunResult(0, 1.4), "bash").startswith("exit 0 in 1.4 s")
    assert "command not found" in shellrun.describe(shellrun.RunResult(127, 0.1), "bash")
    assert "command not found" in shellrun.describe(shellrun.RunResult(9009, 0.1), "cmd")
    assert "exit 2" in shellrun.describe(shellrun.RunResult(2, 0.3), "bash")


@pytest.mark.parametrize(
    "command",
    [
        "ls\x08\x08rm -rf ~",
        "ls\x1b[8m x",
        "ls\x0bz",
        "ls\x00",
        "ls \u202e txt.sh",
        "a\u2028b",
        "r\u200bm -rf x",
        "ls\u2060",
        "ls\ufeff",
    ],
)
def test_control_characters_in_the_reply_are_refused(cfg, executed, monkeypatch, command):
    assert shell.parse_reply(reply(command)) is None
    answers(monkeypatch, "run")
    assert do(cfg, text=reply(command)) == 1
    assert executed == []


def test_control_characters_in_an_edit_are_refused(cfg, executed, monkeypatch):
    monkeypatch.setattr("kunji.editor.edit_text", lambda text, original=None: "ls\x08\x08rm x")
    answers(monkeypatch, "edit", "cancel")
    assert do(cfg) == 1
    assert executed == []


def test_a_tab_is_still_allowed():
    assert shell.parse_reply(reply("echo a\tb")).command == "echo a\tb"


def test_signal_death_becomes_128_plus_signal(cfg, monkeypatch):
    monkeypatch.setattr(shellrun, "execute", lambda c, s, **kw: shellrun.RunResult(-9, 0.5))
    answers(monkeypatch, "run")
    assert do(cfg) == 137


def test_joiners_in_indic_text_are_allowed_but_other_format_chars_are_not():
    from kunji.shell import has_unsafe_chars

    assert not has_unsafe_chars("echo क\u200dष")
    assert not has_unsafe_chars("echo क\u200cष")
    assert has_unsafe_chars("echo क\u200bष")
    assert has_unsafe_chars("echo \u202e x")


@pytest.mark.parametrize(
    "explanation",
    [
        "list\r\x1b[2Kfiles",
        "ok\x1b[8mhidden",
        "a\u202eb",
        "x\u200by",
        "line1\nline2",
        "bell\x07",
    ],
)
def test_control_characters_in_the_explanation_are_removed(explanation):
    proposal = shell.parse_reply(reply("ls", explanation=explanation))
    assert proposal is not None
    assert not shell.has_unsafe_chars(proposal.explanation)
    assert "\x1b" not in proposal.explanation
    assert proposal.explanation.strip() != ""


def test_a_clean_explanation_is_unchanged():
    assert (
        shell.parse_reply(reply("ls", explanation="क\u200dष list")).explanation == "क\u200dष list"
    )

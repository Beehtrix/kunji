"""kunji chat/ask --system-file: read the system prompt from a text file."""

import pytest
from typer.testing import CliRunner

import kunji.cli as cli
import kunji.engine as engine
from kunji import attachments
from kunji.chat import ChatSession
from kunji.cli import app
from kunji.config import Config

runner = CliRunner()
PERSONA = "You are a strict code reviewer.\nAnswer in two sentences.\n"


@pytest.fixture
def sent(monkeypatch):
    """Record the system prompt `kunji ask` sends instead of calling a provider."""
    calls = []

    def fake_stream_turn(cfg, spec, model_id, messages, system, **kwargs):
        calls.append(system)
        return None

    monkeypatch.setattr(engine, "stream_turn", fake_stream_turn)
    return calls


@pytest.fixture
def started(monkeypatch):
    """Record the system prompt `kunji chat` starts a session with, without a terminal."""
    systems = []
    monkeypatch.setattr(cli, "require_interactive", lambda *a, **k: None)
    monkeypatch.setattr(ChatSession, "run", lambda self: systems.append(self.system))
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    cfg.set("chat.system_prompt", "from config")
    cfg.save()
    return systems


def _ask(*args):
    return runner.invoke(app, ["ask", "-m", "ollama:llama", "--raw", *args, "hello"])


@pytest.fixture
def persona(tmp_path):
    path = tmp_path / "persona.txt"
    path.write_bytes(PERSONA.encode("utf-8"))
    return path


def test_ask_sends_the_file_as_system_prompt(sent, persona):
    result = _ask("--system-file", str(persona))

    assert result.exit_code == 0, result.output
    assert sent == [PERSONA.strip()]


def test_ask_normalizes_windows_line_endings(sent, tmp_path):
    path = tmp_path / "crlf.txt"
    path.write_bytes(b"Line one.\r\nLine two.\r\n")

    result = _ask("--system-file", str(path))

    assert result.exit_code == 0, result.output
    assert sent == ["Line one.\nLine two."]


def test_ask_file_wins_over_config_default_and_keeps_utf8(sent, tmp_path):
    cfg = Config.load()
    cfg.set("chat.system_prompt", "from config")
    cfg.save()
    path = tmp_path / "hindi.md"
    path.write_text("हमेशा हिंदी में जवाब दो।\n", encoding="utf-8")

    result = _ask("--system-file", str(path))

    assert result.exit_code == 0, result.output
    assert sent == ["हमेशा हिंदी में जवाब दो।"]


def test_ask_without_the_flag_is_unchanged(sent):
    cfg = Config.load()
    cfg.set("chat.system_prompt", "from config")
    cfg.save()

    assert _ask().exit_code == 0
    assert _ask("-s", "inline").exit_code == 0
    assert sent == ["from config", "inline"]


def test_ask_rejects_system_and_system_file_together(sent, persona):
    result = _ask("-s", "inline", "--system-file", str(persona))

    assert result.exit_code == 2
    assert "either --system or --system-file" in result.output
    assert sent == []


def test_chat_uses_the_file_as_system_prompt(started, persona):
    result = runner.invoke(app, ["chat", "--system-file", str(persona)])

    assert result.exit_code == 0, result.output
    assert started == [PERSONA.strip()]


def test_chat_without_the_flag_keeps_config_and_inline_prompts(started):
    assert runner.invoke(app, ["chat"]).exit_code == 0
    assert runner.invoke(app, ["chat", "-s", "inline"]).exit_code == 0
    assert started == ["from config", "inline"]


def test_chat_rejects_system_and_system_file_together(started, persona):
    result = runner.invoke(app, ["chat", "-s", "inline", "--system-file", str(persona)])

    assert result.exit_code == 2
    assert "either --system or --system-file" in result.output
    assert started == []


def test_direct_calls_without_system_file_still_work(started):
    cli.chat(model=None, system=None, resume=None, last=False, no_history=False)

    assert started == ["from config"]


def _bad_files(tmp_path):
    missing = tmp_path / "nope.md"
    folder = tmp_path / "folder"
    folder.mkdir()
    binary = tmp_path / "blob.bin"
    binary.write_bytes(b"abc\x00def")
    huge = tmp_path / "huge.txt"
    huge.write_text("x" * (attachments.MAX_FILE_BYTES + 1), encoding="utf-8")
    empty = tmp_path / "empty.txt"
    empty.write_text("  \n\n", encoding="utf-8")
    bad = [
        (missing, "File not found"),
        (folder, "is a folder"),
        (binary, "binary"),
        (huge, "the limit is"),
        (empty, "is empty"),
    ]
    locked = tmp_path / "locked.txt"
    locked.write_text("secret", encoding="utf-8")
    locked.chmod(0)
    try:
        locked.read_bytes()
    except OSError:
        bad.append((locked, "Permission denied"))
    return bad


@pytest.mark.parametrize("command", ["ask", "chat"])
def test_bad_files_fail_with_a_clear_error_before_anything_runs(
    command, sent, started, tmp_path, capsys, monkeypatch
):
    for path, message in _bad_files(tmp_path):
        args = ["kunji", command, "--system-file", str(path)]
        if command == "ask":
            args += ["-m", "ollama:llama", "hello"]
        monkeypatch.setattr("sys.argv", args)

        with pytest.raises(SystemExit) as exit_info:
            cli.main()

        err = " ".join(capsys.readouterr().err.split())
        assert exit_info.value.code == 1, path
        assert "--system-file" in err, path
        assert message in err, path
    assert sent == []
    assert started == []

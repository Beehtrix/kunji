"""Tests verifying chat slash commands registry and documentation alignment."""

import re
from pathlib import Path
from unittest.mock import Mock

import pyperclip

from kunji.chat import ChatSession
from kunji.config import Config
from kunji.providers import Message
from kunji.ui.input import SLASH_COMMANDS


def test_command_registry_exposed_and_valid():
    """Verify ChatSession exposes its registered commands without duplication."""
    commands = ChatSession.registered_commands()
    assert commands, "No commands registered in ChatSession"
    for cmd in commands:
        assert cmd.startswith("/"), f"Command {cmd} should start with '/'"
    # Verify exit commands and command handlers are accounted for
    for exit_cmd in ChatSession.EXIT_COMMANDS:
        assert exit_cmd in commands
    for handler_cmd in ChatSession.COMMAND_HANDLERS:
        assert handler_cmd in commands


def test_every_command_in_help_output(console_at):
    """Verify every registered command appears in the /help output and SLASH_COMMANDS."""
    commands = ChatSession.registered_commands()
    console = console_at(120)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg)
    session.cmd_help("")
    help_output = console.export_text(styles=False, clear=False)

    for cmd in commands:
        # Match the command token ensuring boundaries so aliases like /q match accurately
        pattern = rf"(?<![a-zA-Z0-9_-]){re.escape(cmd)}(?![a-zA-Z0-9_-])"
        assert re.search(pattern, help_output), (
            f"Registered command {cmd} missing from /help output"
        )
        assert cmd in SLASH_COMMANDS, f"Registered command {cmd} missing from SLASH_COMMANDS"


def test_every_command_in_readme_in_chat_table():
    """Verify every registered command appears in the README.md 'In chat' table."""
    commands = ChatSession.registered_commands()
    readme_path = Path(__file__).resolve().parent.parent / "README.md"
    readme_text = readme_path.read_text(encoding="utf-8")

    assert "### In chat" in readme_text, "Missing '### In chat' section in README.md"
    in_chat_section = readme_text.split("### In chat", 1)[1].split("\n## ", 1)[0]

    for cmd in commands:
        pattern = rf"(?<![a-zA-Z0-9_-]){re.escape(cmd)}(?![a-zA-Z0-9_-])"
        assert re.search(pattern, in_chat_section), (
            f"Registered command {cmd} missing from README.md 'In chat' table"
        )


def test_aliases_behavior():
    """Verify command aliases map to expected behavior."""
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg)

    # Exit aliases
    for cmd in ("/exit", "/quit", "/q"):
        assert session.command(cmd) == "exit"

    # Clear / new aliases map to same handler
    assert ChatSession.COMMAND_HANDLERS["/clear"] == ChatSession.COMMAND_HANDLERS["/new"]


def test_copy_uses_latest_assistant_response(console_at, monkeypatch):
    console = console_at(120)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg)
    session.messages.extend(
        [
            Message("assistant", "Older reply"),
            Message("assistant", "Latest reply"),
            Message("user", "Follow-up question"),
        ]
    )
    copy = Mock()
    monkeypatch.setattr("kunji.chat.pyperclip.copy", copy)

    session.command("/copy")

    copy.assert_called_once_with("Latest reply")
    assert "Copied the latest assistant response" in console.export_text(styles=False)


def test_copy_without_assistant_response(console_at, monkeypatch):
    console = console_at(120)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg)
    copy = Mock()
    monkeypatch.setattr("kunji.chat.pyperclip.copy", copy)

    session.command("/copy")

    copy.assert_not_called()
    assert "No response to copy yet." in console.export_text(styles=False)


def test_copy_handles_unavailable_clipboard(console_at, monkeypatch):
    console = console_at(120)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg)
    session.messages.append(Message("assistant", "Latest reply"))
    copy = Mock(side_effect=pyperclip.PyperclipException("Clipboard unavailable"))
    monkeypatch.setattr("kunji.chat.pyperclip.copy", copy)

    session.command("/copy")

    copy.assert_called_once_with("Latest reply")
    output = console.export_text(styles=False)
    assert "Could not copy to the clipboard." in output
    assert "Copied the latest assistant response" not in output


def _toolbar_session(n_files: int) -> ChatSession:
    from pathlib import Path

    from kunji.attachments import Attachment

    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg)
    session.pending = [Attachment(Path(f"f{i}.py"), "x", 1) for i in range(n_files)]
    return session


def test_toolbar_shows_pending_files_only_when_present():
    assert "file" not in _toolbar_session(0).toolbar(width=120)
    assert "\U0001f4ce 1 file  ·" in _toolbar_session(1).toolbar(width=120)
    assert "\U0001f4ce 2 files  ·  /help" in _toolbar_session(2).toolbar(width=120)


def test_toolbar_keeps_files_on_narrow_terminals():
    from rich.cells import cell_len

    session = _toolbar_session(2)
    line = session.toolbar(width=40)
    assert cell_len(line) <= 40
    assert "2 files" in line and session.ref in line
    assert "/help" not in line
    assert cell_len(_toolbar_session(0).toolbar(width=40)) <= 40


def test_toolbar_shortens_long_model_names_at_every_width():
    from rich.cells import cell_len

    from kunji.attachments import Attachment

    ref = "groq:llama-3.3-70b-versatile"
    for n_files in (0, 2):
        session = _toolbar_session(n_files)
        session.cfg.set("default_model", ref)
        session = ChatSession(session.cfg)
        session.pending = [Attachment(Path(f"f{i}.py"), "x", 1) for i in range(n_files)]
        for width in range(40, 201):
            line = session.toolbar(width=width)
            assert cell_len(line) <= width, (width, line)
            if n_files:
                assert f"{n_files} files" in line
        narrow = session.toolbar(width=40)
        assert narrow.strip().startswith("groq:")
        assert ("…" in narrow) == bool(n_files)
        assert ref in session.toolbar(width=200)

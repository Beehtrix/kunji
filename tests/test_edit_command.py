"""Tests for /edit and the external editor helper. The editor is always mocked."""

import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from kunji import editor
from kunji.chat import ChatSession
from kunji.config import Config
from kunji.providers import Message


def _fake_editor(monkeypatch, new_text, returncode=0):
    seen = {}

    def run(argv, **kwargs):
        seen["argv"] = argv
        seen["mode"] = stat.S_IMODE(Path(argv[-1]).parent.stat().st_mode)
        seen["before"] = Path(argv[-1]).read_text(encoding="utf-8")
        if new_text is not None:
            Path(argv[-1]).write_text(new_text, encoding="utf-8")
        return subprocess.CompletedProcess(argv, returncode)

    monkeypatch.setattr("kunji.editor.subprocess.run", run)
    return seen


@pytest.fixture
def editor_env(monkeypatch):
    monkeypatch.setenv("EDITOR", "myed")
    monkeypatch.delenv("VISUAL", raising=False)


def _session(sent):
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg)
    session.messages.extend([Message("user", "old q"), Message("assistant", "old a")])
    session.send = lambda text, **kw: (
        sent.append(text),
        session.messages.extend([Message("user", text), Message("assistant", "new a")]),
    )
    return session


def test_edit_replaces_last_turn_and_sends(console_at, monkeypatch, editor_env):
    console_at(120)
    seen = _fake_editor(monkeypatch, "new q\n")
    sent = []
    session = _session(sent)
    session.command("/edit")
    assert seen["before"] == "old q"
    assert seen["argv"][0] == "myed" and seen["argv"][-1].endswith(".md")
    assert sent == ["new q"]
    assert [m.content for m in session.messages] == ["new q", "new a"]
    assert not Path(seen["argv"][-1]).exists()


@pytest.mark.parametrize("content", [None, "old q\n", "old q", "  \n"])
def test_edit_unchanged_or_empty_does_nothing(console_at, monkeypatch, editor_env, content):
    console_at(120)
    _fake_editor(monkeypatch, content)
    sent = []
    session = _session(sent)
    session.command("/edit")
    assert sent == []
    assert [m.content for m in session.messages] == ["old q", "old a"]


def test_edit_editor_missing(console_at, monkeypatch, editor_env):
    console_at(120)
    monkeypatch.setattr("kunji.editor.subprocess.run", Mock(side_effect=FileNotFoundError()))
    sent = []
    session = _session(sent)
    session.command("/edit")
    assert sent == [] and len(session.messages) == 2
    assert session.messages[0].content == "old q"


def test_edit_nothing_to_edit(console_at):
    console = console_at(120)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    ChatSession(cfg).command("/edit")
    assert "Nothing to edit" in console.export_text(styles=False)


def test_edit_failed_send_restores_messages(console_at, monkeypatch, editor_env):
    console_at(120)
    _fake_editor(monkeypatch, "new q")
    session = _session([])
    session.send = lambda text, **kw: None  # a failed send drops the new message
    session.command("/edit")
    assert [m.content for m in session.messages] == ["old q", "old a"]


def test_editor_resolution_order(monkeypatch):
    monkeypatch.setenv("EDITOR", "vim")
    monkeypatch.setenv("VISUAL", "code --wait")
    assert editor.editor_command() == ["code", "--wait"]
    monkeypatch.delenv("VISUAL")
    assert editor.editor_command() == ["vim"]


def test_editor_fallbacks(monkeypatch):
    monkeypatch.delenv("EDITOR", raising=False)
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setattr("kunji.editor.sys.platform", "linux")
    monkeypatch.setattr("kunji.editor.shutil.which", lambda n: "/bin/vi" if n == "vi" else None)
    assert editor.editor_command() == ["vi"]
    monkeypatch.setattr("kunji.editor.shutil.which", lambda n: None)
    with pytest.raises(editor.EditorError):
        editor.editor_command()


def test_editor_windows(monkeypatch):
    monkeypatch.setattr("kunji.editor.sys.platform", "win32")
    monkeypatch.delenv("EDITOR", raising=False)
    monkeypatch.delenv("VISUAL", raising=False)
    assert editor.editor_command() == ["notepad"]
    monkeypatch.setenv("EDITOR", r'"C:\Program Files\Notepad++\notepad++.exe" -multiInst')
    assert editor.editor_command() == [r"C:\Program Files\Notepad++\notepad++.exe", "-multiInst"]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_editor_draft_lives_in_private_dir(monkeypatch, editor_env):
    seen = _fake_editor(monkeypatch, "changed")
    editor.edit_text("hi")
    folder = Path(seen["argv"][-1]).parent
    assert seen["argv"][-1].endswith(".md")
    assert seen["mode"] == 0o700
    assert not folder.exists()


def test_editor_nonzero_exit(monkeypatch, editor_env):
    _fake_editor(monkeypatch, "x", returncode=1)
    with pytest.raises(editor.EditorError):
        editor.edit_text("hi")


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_editor_unmatched_quote_is_editor_error(monkeypatch, platform):
    monkeypatch.setattr("kunji.editor.sys.platform", platform)
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setenv("EDITOR", 'code "unclosed')
    with pytest.raises(editor.EditorError):
        editor.editor_command()


def test_edit_failed_send_keeps_edited_draft(console_at, monkeypatch, editor_env):
    console_at(120)
    seen = _fake_editor(monkeypatch, "new q")
    session = _session([])
    session.send = lambda text, **kw: None  # the resend fails
    session.command("/edit")
    assert [m.content for m in session.messages] == ["old q", "old a"]
    seen = _fake_editor(monkeypatch, None)
    session.command("/edit")
    assert seen["before"] == "new q"


def test_edit_draft_does_not_survive_new_conversation(console_at, monkeypatch, editor_env):
    console_at(120)
    seen = _fake_editor(monkeypatch, "edited")
    session = _session([])
    session.send = lambda text, **kw: None  # the resend fails, so the draft is kept
    session.command("/edit")
    assert session.edit_draft is not None
    session.command("/new")
    session.messages.extend([Message("user", "old q"), Message("assistant", "old a")])
    session.command("/edit")
    assert seen["before"].strip() == "old q"


def test_edit_stopped_resend_restores_old_turn(console_at, monkeypatch, editor_env):
    from kunji.engine import TurnResult
    from kunji.providers import Usage

    console_at(120)
    _fake_editor(monkeypatch, "new q")
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg)
    session.save_history = False
    session.messages.extend([Message("user", "old q"), Message("assistant", "old a")])
    session.budget_allows = lambda spec: True
    # Stopped before the first token: an empty, interrupted result.
    session._answer_with_fallback = lambda: TurnResult(
        session.spec, "llama", "", Usage(), None, 0.1, interrupted=True
    )
    session.command("/edit")
    assert [m.content for m in session.messages] == ["old q", "old a"]
    seen = _fake_editor(monkeypatch, None)
    session.command("/edit")
    assert seen["before"] == "new q"


def test_edit_draft_write_failure_is_editor_error(monkeypatch, editor_env):
    def boom(*a, **kw):
        raise OSError("disk full")

    monkeypatch.setattr("kunji.editor.tempfile.mkdtemp", boom)
    with pytest.raises(editor.EditorError):
        editor.edit_text("x")


def test_edit_draft_file_write_failure_cleans_up(monkeypatch, editor_env, tmp_path):
    made = tmp_path / "d"
    made.mkdir()
    monkeypatch.setattr("kunji.editor.tempfile.mkdtemp", lambda **kw: str(made))
    monkeypatch.setattr("builtins.open", Mock(side_effect=OSError("read-only")))
    with pytest.raises(editor.EditorError):
        editor.edit_text("x")
    assert not made.exists()


def test_edit_ctrl_c_in_editor_cancels(console_at, monkeypatch, editor_env):
    console_at(120)
    monkeypatch.setattr("kunji.editor.subprocess.run", Mock(side_effect=KeyboardInterrupt()))
    sent = []
    session = _session(sent)
    session.command("/edit")
    assert sent == []
    assert [m.content for m in session.messages] == ["old q", "old a"]


def test_edit_retained_draft_can_be_sent_unchanged(console_at, monkeypatch, editor_env):
    console_at(120)
    _fake_editor(monkeypatch, "new q")
    sent = []
    session = _session(sent)
    session.send = lambda text, **kw: None  # the first resend fails
    session.command("/edit")
    assert session.edit_draft is not None
    session.send = lambda text, **kw: (
        sent.append(text),
        session.messages.extend([Message("user", text), Message("assistant", "a")]),
    )
    _fake_editor(monkeypatch, None)  # save the retained draft without changes
    session.command("/edit")
    assert sent == ["new q"]


def test_edit_stopped_resend_keeps_files_added_with_file(console_at, monkeypatch, editor_env):
    from kunji.attachments import Attachment
    from kunji.engine import TurnResult
    from kunji.providers import Usage

    console_at(120)
    _fake_editor(monkeypatch, "new q")
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg)
    session.save_history = False
    session.messages.extend([Message("user", "old q"), Message("assistant", "old a")])
    note = Attachment(Path("notes.txt"), "some notes", 10)
    session.pending.append(note)
    session.budget_allows = lambda spec: True
    session._answer_with_fallback = lambda: TurnResult(
        session.spec, "llama", "", Usage(), None, 0.1, interrupted=True
    )
    session.command("/edit")
    assert [m.content for m in session.messages] == ["old q", "old a"]
    assert session.pending == [note]

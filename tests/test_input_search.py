"""Ctrl+R reverse history search in the chat prompt."""

from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from kunji.ui.input import chat_prompt

CTRL_R = "\x12"
CTRL_J = "\n"


def _prompt(history_file, keys):
    """Type `keys` into a fresh chat prompt; returns what prompt() returned."""
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        session = chat_prompt(history_file, lambda: [], lambda: "")
        pipe.send_text(keys)
        return session.prompt()


def test_ctrl_r_enter_puts_match_in_input_without_sending(tmp_path):
    hist = str(tmp_path / "history.txt")
    _prompt(hist, "first message\r")
    _prompt(hist, "second one\r")
    # The edit between the Enters proves the first Enter accepted instead of sending.
    assert _prompt(hist, f"{CTRL_R}first\r\x05 edited\r") == "first message edited"


def test_ctrl_r_restores_multiline_message(tmp_path):
    hist = str(tmp_path / "history.txt")
    _prompt(hist, f"line one{CTRL_J}line two{CTRL_J}line three\r")
    _prompt(hist, "other\r")
    # Edit between the Enters; Ctrl+E moves to the end of the current line.
    result = _prompt(hist, f"{CTRL_R}line two\r\x05 edited\r")
    assert result == "line one\nline two edited\nline three"


def test_ctrl_r_works_with_in_memory_history():
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        session = chat_prompt(None, lambda: [], lambda: "")
        pipe.send_text("alpha beta\r")
        session.prompt()
        pipe.send_text("gamma\r")
        session.prompt()
        pipe.send_text(f"{CTRL_R}beta\r\x05 edited\r")
        assert session.prompt() == "alpha beta edited"

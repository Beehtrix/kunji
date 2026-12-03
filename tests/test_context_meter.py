"""The chat toolbar shows how full the model's context window is: `ctx 38%`."""

import pytest
from rich.cells import cell_len

from kunji import checkin
from kunji.chat import ChatSession
from kunji.config import Config
from kunji.providers import Message
from kunji.providers.base import estimate_tokens

REF = "ollama:llama"
LIMIT = 1000


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(checkin, "check_updates_in_background", lambda cfg: None)
    monkeypatch.delenv("NO_COLOR", raising=False)


def _session(limit=LIMIT):
    cfg = Config.load()
    cfg.set("default_model", REF)
    if limit is not None:
        cfg.set("context_limits", {REF: limit})
    return ChatSession(cfg)


def _fill(session, fraction):
    """Make the conversation about `fraction` of the limit, from a reported token count."""
    session.messages = [Message("user", "hi"), Message("assistant", "hello")]
    session.known_tokens = int(LIMIT * fraction)
    session.known_messages = 2
    session.known_ref = session.ref


def test_meter_shows_percentage_of_the_limit():
    session = _session()
    _fill(session, 0.38)
    text = session.toolbar_text(width=120)
    assert "  ·  ctx 38%  ·  " in text, text
    assert ("class:bar-ok", "38%") in session.toolbar(width=120)


def test_meter_turns_amber_at_75_and_red_at_90():
    cases = [(0.74, "class:bar-ok"), (0.75, "class:bar-warn"), (0.89, "class:bar-warn")]
    cases += [(0.90, "class:bar-error"), (1.2, "class:bar-error")]
    for fraction, cls in cases:
        session = _session()
        _fill(session, fraction)
        pct = f"{int(fraction * 100)}%"
        assert (cls, pct) in session.toolbar(width=120), (fraction, session.toolbar(width=120))


def test_meter_uses_a_real_count_and_estimates_otherwise():
    session = _session()
    session.messages = [Message("user", "x" * 400)]
    estimated = estimate_tokens(session.system) + session.messages[0].estimated_tokens()
    assert f"ctx {int(estimated / LIMIT * 100)}%" in session.toolbar_text(width=120)
    _fill(session, 0.5)
    assert "ctx 50%" in session.toolbar_text(width=120)


def test_meter_is_hidden_when_the_limit_is_unknown():
    session = _session(limit=None)
    assert "ctx" not in session.toolbar_text(width=120)


def test_narrow_terminals_show_only_the_percentage():
    session = _session()
    _fill(session, 0.38)
    assert "ctx" not in session.toolbar_text(width=59)
    assert "38%" in session.toolbar_text(width=59)
    assert "ctx 38%" in session.toolbar_text(width=60)


def test_meter_fits_every_width_from_40_to_200():
    session = _session()
    _fill(session, 0.82)
    for width in range(40, 201):
        line = session.toolbar_text(width=width)
        assert cell_len(line) <= width, (width, line)
        assert "82%" in line, (width, line)


def test_meter_has_no_colour_class_with_no_color(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    session = _session()
    _fill(session, 0.95)
    fragments = session.toolbar(width=120)
    assert ("class:bar-error", "95%") not in fragments
    assert ("class:bottom-toolbar.text", "95%") in fragments


def test_meter_percentage_uses_integer_maths():
    session = _session()
    session.messages = [Message("user", "hi"), Message("assistant", "hello")]
    for tokens, shown in ((580, "58%"), (290, "29%"), (749, "74%"), (750, "75%")):
        session.known_tokens, session.known_messages, session.known_ref = tokens, 2, session.ref
        assert shown in session.toolbar_text(width=120), (tokens, session.toolbar_text(width=120))

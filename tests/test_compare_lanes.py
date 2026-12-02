"""The live race view in `kunji compare`: one lane per model, at any terminal width."""

import pytest
from rich.console import Console

from kunji import compare
from kunji.compare import Lane, LanesView
from kunji.engine import TurnResult
from kunji.providers import ProviderError
from kunji.providers.base import Usage
from kunji.ui.theme import THEME

WIDTHS = [40, 50, 63, 64, 80, 120, 200]
REFS = ["groq:llama-3.3-70b-versatile", "gemini:gemini-2.5-flash", "anthropic:claude-sonnet-4-5"]


def result(elapsed: float, tokens: int = 120) -> TurnResult:
    return TurnResult(None, "m", "text", Usage(output_tokens=tokens), None, elapsed)  # type: ignore[arg-type]


def race() -> list[Lane]:
    done = Lane(REFS[0], started=100.0, chars=480, result=result(0.3))
    streaming = Lane(REFS[1], started=100.0, chars=164)
    waiting = Lane(REFS[2], started=100.0)
    return [done, streaming, waiting]


def render(lanes: list[Lane], width: int, now: float = 100.4) -> list[str]:
    console = Console(width=width, record=True, color_system=None, theme=THEME)
    console.print(LanesView(lanes, clock=lambda: now))
    return console.export_text(styles=False).splitlines()


@pytest.mark.parametrize("width", WIDTHS)
def test_lanes_fit_every_width(width):
    lanes = race() + [Lane("openrouter:x", started=100.0, error="HTTP 401 " + "bad " * 40)]
    lines = render(lanes, width)
    assert lines
    for line in lines:
        assert len(line) <= width, f"overflow at {width}: {line!r}"


@pytest.mark.parametrize("width", WIDTHS)
def test_each_state_is_shown(width):
    text = "\n".join(render(race(), width))
    assert "done 0.3s" in text
    assert "⚡ fastest" in text
    assert "streaming…" in text
    assert "41 tok" in text
    assert "waiting 0.4s" in text
    assert text.count("▰") + text.count("▱") == (10 if width >= 64 else 8) * 3


def test_wide_layout_is_one_line_per_lane():
    assert len(render(race(), 80)) == 3
    assert len(render(race(), 40)) == 6


def test_bar_is_relative_to_the_longest_answer():
    done = Lane("a:x", started=0, chars=400, result=result(1.0))
    half = Lane("b:y", started=0, chars=200)
    leader = Lane("c:z", started=0, chars=400)
    lines = render([done, half, leader], 80, now=1.0)
    assert lines[0].count("▰") == 10
    assert lines[1].count("▰") == 5
    assert lines[2].count("▰") == 9  # a streaming lane never looks finished


def test_waiting_lane_has_an_empty_bar():
    lines = render([Lane("a:x", started=0), Lane("b:y", started=0, chars=40)], 80, now=1.0)
    assert lines[0].count("▰") == 0
    assert lines[1].count("▰") == 9


def test_fastest_badge_goes_to_the_quickest_finisher_only():
    a = Lane("a:x", started=0, result=result(2.0))
    b = Lane("b:y", started=0, result=result(0.9))
    text = "\n".join(render([a, b], 80))
    assert text.count("⚡ fastest") == 1
    assert "⚡" in render([a, b], 80)[1]


def test_no_badge_for_a_single_model_or_failures():
    assert "fastest" not in "\n".join(render([Lane("a:x", started=0, result=result(1))], 80))
    failed = Lane("a:x", started=0, error="boom")
    ok = Lane("b:y", started=0, result=result(1))
    lines = render([failed, ok], 80)
    assert "fastest" not in lines[0]
    assert "fastest" in lines[1]


def test_failed_lane_shows_a_short_reason():
    lane = Lane("a:x", started=0, error="HTTP 500\n" + "very long detail " * 20)
    lines = render([lane], 200)
    assert lines[0].startswith("✗ ")
    assert "failed: HTTP 500 very long detail" in lines[0]
    assert "…" in lines[0]
    assert len(lines[0].rstrip()) < 120


def test_long_model_names_are_cut_not_wrapped():
    lane = Lane("openrouter:" + "x" * 80, started=0, chars=40)
    for width in (40, 80):
        lines = render([lane], width)
        assert len(lines) == (2 if width < 64 else 1)
        assert "…" in lines[0]


def test_colour_is_never_the_only_signal():
    console = Console(width=80, record=True, color_system=None, theme=THEME)
    console.print(LanesView(race(), clock=lambda: 100.4))
    plain = console.export_text(styles=False)
    assert "✓" in plain and "done" in plain and "waiting" in plain


def test_collect_lanes_streams_and_redacts(monkeypatch, console_at):
    out = console_at(60)
    monkeypatch.setattr(compare, "refresh_in_background", lambda cfg: None)
    monkeypatch.setattr(compare, "Catalog", lambda cfg: None)
    monkeypatch.setattr(compare, "resolve_ref", lambda cfg, ref: (type("S", (), {})(), ref))
    monkeypatch.setattr(compare, "key_for", lambda spec: ("sk-secret-123", "env"))

    def fake_stream(cfg, spec, model, messages, *, catalog, on_text):
        if model == "bad:m":
            raise ProviderError("denied for key sk-secret-123")
        on_text("hello world")
        return result(0.2)

    monkeypatch.setattr(compare, "stream_turn", fake_stream)
    lanes = compare.collect_lanes(None, "hi", ["ok:m", "bad:m"])  # type: ignore[arg-type]
    assert lanes[0].result and lanes[0].chars == 11
    text = out.export_text(styles=False)
    assert "done 0.2s" in text
    assert "failed:" in text
    assert "sk-secret-123" not in text

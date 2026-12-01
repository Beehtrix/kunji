"""The "Thinking…" shimmer: same words every frame, colour moves only when allowed."""

import pytest
from rich.console import Console

from kunji.config import Config, ConfigError, validate_setting
from kunji.ui import StreamView
from kunji.ui.components import shimmer_text
from kunji.ui.theme import DARK, LIGHT, THEME, apply_theme

TIMES = [0.0, 0.2, 0.5, 0.9, 1.3, 1.7]


def render(view, now, **console_kwargs):
    view.clock = lambda: now
    view.started = now - 1.0  # always "1.0s" elapsed, so only the shimmer can differ
    console = Console(theme=THEME, width=60, record=True, get_time=lambda: 0.0, **console_kwargs)
    console.print(view)
    return console


def styles_of(console):
    return console.export_text(styles=True, clear=False)


def make(motion=True):
    view = StreamView(motion=motion, clock=lambda: 0.0)
    return view


def test_shimmer_text_content_never_changes():
    for now in TIMES:
        assert shimmer_text("Thinking…", now).plain == "Thinking…"


@pytest.mark.parametrize("name, pal", [("dark", DARK), ("light", LIGHT)])
def test_shimmer_uses_only_theme_greys_and_moves(name, pal):
    apply_theme(name)
    try:
        seen = [[span.style for span in shimmer_text("Thinking…", t).spans] for t in TIMES]
    finally:
        apply_theme("dark")
    assert {s for row in seen for s in row} <= set(pal.shimmer)
    assert len({tuple(row) for row in seen}) > 1


def test_shimmer_is_a_pure_function_of_time():
    first = shimmer_text("Thinking…", 0.4).spans
    second = shimmer_text("Thinking…", 0.4).spans
    assert first == second
    later = shimmer_text("Thinking…", 0.4 + 1.8).spans
    assert first == later


def test_view_text_unchanged_and_styles_vary_in_a_terminal():
    outs = [render(make(), t, force_terminal=True, color_system="truecolor") for t in TIMES]
    plain = {o.export_text(styles=False, clear=False) for o in outs}
    assert len(plain) == 1
    assert len({styles_of(o) for o in outs}) > 1


@pytest.mark.parametrize(
    "kwargs, motion",
    [
        ({"force_terminal": True, "color_system": "truecolor", "no_color": True}, True),
        ({"force_terminal": False}, True),
        ({"force_terminal": True, "color_system": None}, True),
        ({"force_terminal": True, "color_system": "truecolor"}, False),
    ],
    ids=["no_color", "not_a_terminal", "no_colour_system", "motion_off"],
)
def test_no_variation_when_disabled(kwargs, motion):
    outs = {styles_of(render(make(motion), t, **kwargs)) for t in TIMES}
    assert len(outs) == 1


def test_motion_setting(tmp_path):
    cfg = Config({}, tmp_path / "c.toml")
    assert cfg.motion is True
    cfg.set("display.motion", False)
    assert cfg.motion is False
    validate_setting("display.motion", True)
    with pytest.raises(ConfigError):
        validate_setting("display.motion", "sometimes")

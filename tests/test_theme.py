import pytest
from rich.console import Console
from rich.style import Style as RichStyle

from kunji.config import ConfigError, validate_setting
from kunji.ui import theme
from kunji.ui.input import picker_style, prompt_style
from kunji.ui.theme import DARK, LIGHT, apply_theme, detect_background, palette


def _lum(h: str) -> float:
    c = [int(h[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_every_colour_is_hex():
    for pal in (DARK, LIGHT):
        for name, value in vars(pal).items():
            if name in ("code_theme", "syntax_theme"):
                continue
            for colour in value if isinstance(value, tuple) else (value,):
                assert colour.startswith("#") and len(colour) == 7, (name, colour)


@pytest.mark.parametrize("name", ["accent", "warn", "error", "dim"])
def test_light_text_colours_have_body_contrast_on_white(name):
    assert contrast(getattr(LIGHT, name), "#ffffff") >= 4.5


def test_light_borders_and_chips_have_ui_contrast_on_white():
    assert contrast(LIGHT.border, "#ffffff") >= 3
    assert contrast(LIGHT.chip_bg, "#ffffff") >= 3
    assert contrast(LIGHT.chip_fg, LIGHT.chip_bg) >= 4.5
    assert contrast(LIGHT.button_fg, LIGHT.accent) >= 4.5
    assert contrast(LIGHT.muted_fg, LIGHT.muted_bg) >= 4.5
    assert contrast(LIGHT.menu_fg, LIGHT.menu_bg) >= 4.5
    assert contrast(LIGHT.dim, LIGHT.menu_bg) >= 4.5
    assert contrast(LIGHT.chip_fg, LIGHT.menu_current_meta_bg) >= 4.5


def test_light_shimmer_has_contrast_on_white_and_gets_darker_toward_the_core():
    rest, edge, core = LIGHT.shimmer
    assert contrast(rest, "#ffffff") >= 4.5
    assert contrast(core, "#ffffff") > contrast(edge, "#ffffff") > contrast(rest, "#ffffff")


def test_apply_theme_switches_existing_console():
    console = Console(theme=theme.THEME, force_terminal=True, color_system="truecolor")
    assert console.get_style("k.dim") == RichStyle.parse(DARK.dim)
    assert apply_theme("light") == "light"
    assert console.get_style("k.dim") == RichStyle.parse(LIGHT.dim)
    assert palette() is LIGHT
    apply_theme("dark")
    assert console.get_style("k.dim") == RichStyle.parse(DARK.dim)


def test_prompt_and_picker_styles_follow_the_theme():
    apply_theme("light")
    attrs = dict(prompt_style().style_rules)
    assert LIGHT.accent.lstrip("#") in attrs["prompt"]
    assert any(LIGHT.accent in rule for _, rule in picker_style().style_rules)
    apply_theme("dark")
    assert any(DARK.accent in rule for _, rule in picker_style().style_rules)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0;15", "light"),
        ("15;0", "dark"),
        ("0;default;15", "light"),
        ("0;7", "light"),
        ("", "dark"),
        ("garbage", "dark"),
    ],
)
def test_detect_background(value, expected):
    assert detect_background({"COLORFGBG": value} if value else {}) == expected


def test_auto_uses_detection(monkeypatch):
    monkeypatch.setenv("COLORFGBG", "0;15")
    assert apply_theme("auto") == "light"
    monkeypatch.delenv("COLORFGBG")
    assert apply_theme("auto") == "dark"


def test_unknown_value_falls_back_to_dark():
    assert apply_theme("neon") == "dark"


@pytest.mark.parametrize("value", ["dark", "light", "auto"])
def test_validate_accepts_themes(value):
    validate_setting("display.theme", value)


@pytest.mark.parametrize("value", ["blue", "", 1, True])
def test_validate_rejects_other_themes(value):
    with pytest.raises(ConfigError):
        validate_setting("display.theme", value)


def test_config_set_applies_theme(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from kunji.cli import app

    monkeypatch.setenv("KUNJI_HOME", str(tmp_path))
    result = CliRunner().invoke(app, ["config", "set", "display.theme", "light"])
    assert result.exit_code == 0, result.output
    assert palette() is LIGHT
    bad = CliRunner().invoke(app, ["config", "set", "display.theme", "pink"])
    assert bad.exit_code == 2


def test_default_theme_is_dark():
    from kunji.config import DEFAULTS

    assert DEFAULTS["display"]["theme"] == "dark"


def test_saved_theme_applies_to_commands_that_skip_load_config(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from kunji.cli import app

    monkeypatch.setenv("KUNJI_HOME", str(tmp_path))
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.toml").write_text(
        '[display]\ntheme = "light"\n', encoding="utf-8"
    )
    apply_theme("dark")
    try:
        result = CliRunner().invoke(app, ["config", "path"])
        assert result.exit_code == 0, result.output
        assert palette() is LIGHT
        assert theme.THEME.styles["k.accent"] == RichStyle.parse(LIGHT.accent)
    finally:
        apply_theme("dark")


def test_broken_config_does_not_stop_config_path(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from kunji.cli import app

    monkeypatch.setenv("KUNJI_HOME", str(tmp_path))
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.toml").write_text("not [valid toml", encoding="utf-8")
    apply_theme("light")
    try:
        result = CliRunner().invoke(app, ["config", "path"])
        assert result.exit_code == 0, result.output
        assert palette() is DARK
    finally:
        apply_theme("dark")

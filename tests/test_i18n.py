"""The message catalog, display.language, and the translated home menu at 40, 80 and 120 columns.

Width: Rich counts terminal cells, not characters. A Devanagari consonant takes one cell and
vowel signs, nasal marks and the virama take none, so `len(line)` over-counts Hindi text. These
tests therefore measure with `cell_len`, the same model Rich lays tables out with.
"""

import pytest
from rich.cells import cell_len
from typer.testing import CliRunner

from kunji import i18n
from kunji.cli import app, load_config
from kunji.config import Config, ConfigError, validate_setting
from kunji.i18n import current_language, resolve_language, set_language, t
from kunji.locales import en, hi

WIDTHS = [40, 80, 120]
CAP = 100  # display.max_width default


# Catalog -------------------------------------------------------------------------


def test_english_is_the_default():
    assert current_language() == "en"
    assert t("home.bye") == "bye"


def test_hindi_text_after_set_language():
    assert set_language("hi") == "hi"
    assert t("home.bye") == hi.MESSAGES["home.bye"] != en.MESSAGES["home.bye"]


@pytest.mark.parametrize("code", ["fr", "", None, 3, "HI "])
def test_unknown_language_means_english_but_case_and_spaces_are_forgiven(code):
    expected = "hi" if code == "HI " else "en"
    assert resolve_language(code) == expected


def test_fields_are_filled_in():
    assert t("home.menu.upgrade_note", version="1.2.3") == "1.2.3 is ready"
    set_language("hi")
    assert "1.2.3" in t("home.menu.upgrade_note", version="1.2.3")


def test_missing_translation_falls_back_to_english(monkeypatch):
    monkeypatch.setitem(i18n.LANGUAGES, "hi", ("हिन्दी", {}))
    set_language("hi")
    assert t("home.bye") == "bye"


def test_unknown_key_returns_the_key():
    assert t("no.such.key") == "no.such.key"


def test_broken_translation_falls_back_to_english(monkeypatch):
    bad = dict(hi.MESSAGES, **{"home.menu.upgrade_note": "{oops} तैयार है"})
    monkeypatch.setitem(i18n.LANGUAGES, "hi", ("हिन्दी", bad))
    set_language("hi")
    assert t("home.menu.upgrade_note", version="2.0") == "2.0 is ready"


def test_hindi_has_every_english_key_with_the_same_fields():
    assert hi.MESSAGES.keys() == en.MESSAGES.keys()
    for key, text in en.MESSAGES.items():
        assert i18n.placeholders(hi.MESSAGES[key]) == i18n.placeholders(text), key


def test_commands_and_provider_names_stay_english():
    # "doctor" is a command; Groq, Gemini and Ollama are provider names.
    assert "(doctor)" in hi.MESSAGES["home.menu.doctor"]
    for name in ("Groq", "Gemini", "Ollama"):
        assert name in hi.MESSAGES["home.welcome"]
    assert "kunji" in hi.MESSAGES["home.menu.upgrade"]


# display.language ----------------------------------------------------------------


def test_default_is_english():
    assert Config.load().get("display.language") == "en"


@pytest.mark.parametrize("value", ["en", "hi"])
def test_validate_accepts_languages(value):
    validate_setting("display.language", value)


@pytest.mark.parametrize("value", ["fr", "", "HI", 1, True, None])
def test_validate_rejects_other_languages(value):
    with pytest.raises(ConfigError):
        validate_setting("display.language", value)


def test_config_set_switches_language_and_rejects_bad_values():
    result = CliRunner().invoke(app, ["config", "set", "display.language", "hi"])
    assert result.exit_code == 0, result.output
    assert current_language() == "hi"
    assert Config.load().get("display.language") == "hi"
    bad = CliRunner().invoke(app, ["config", "set", "display.language", "fr"])
    assert bad.exit_code == 2
    assert Config.load().get("display.language") == "hi"


def test_load_config_applies_saved_language():
    cfg = Config.load()
    cfg.set("display.language", "hi")
    cfg.save()
    load_config()
    assert current_language() == "hi"


def test_an_invalid_language_in_the_file_means_english():
    cfg = Config.load()
    cfg.set("display.language", "klingon")
    cfg.save()
    load_config()
    assert current_language() == "en"


def test_every_command_starts_in_the_saved_language():
    cfg = Config.load()
    cfg.set("display.language", "hi")
    cfg.save()
    result = CliRunner().invoke(app, ["config", "path"])
    assert result.exit_code == 0
    assert current_language() == "hi"


# Home menu -----------------------------------------------------------------------


@pytest.fixture
def home_mod(monkeypatch):
    from kunji import home

    monkeypatch.setattr(home.checkin, "check_updates_in_background", lambda cfg: None)
    return home


def make_home(home_mod, language, model=""):
    cfg = Config.load()
    cfg.set("display.language", language)
    cfg.set("default_model", model)
    cfg.save()
    load_config()
    return home_mod.Home()


def labels(home):
    return [c.title for c in home.main_choices() if str(getattr(c, "value", "")).strip()]


def has_devanagari(text):
    return any("\u0900" <= ch <= "\u097f" for ch in text)


@pytest.mark.parametrize("model", ["", "ollama:llama3.2"])
def test_menu_actions_do_not_depend_on_language(home_mod, model):
    en_values = [getattr(c, "value", None) for c in make_home(home_mod, "en", model).main_choices()]
    hi_values = [getattr(c, "value", None) for c in make_home(home_mod, "hi", model).main_choices()]
    assert en_values == hi_values


def test_menu_is_hindi_except_commands_and_models(home_mod):
    home = make_home(home_mod, "hi", "ollama:llama3.2")
    titles = labels(home)
    assert all(has_devanagari(title) for title in titles)
    chat = next(c for c in home.main_choices() if getattr(c, "value", None) == "chat")
    assert "ollama:llama3.2" in chat.title  # provider:model stays English
    prompt = next(c for c in home.main_choices() if getattr(c, "value", None) == "prompt")
    assert "@explain, @commit" in prompt.title


def test_menu_notes_line_up_in_both_languages(home_mod):
    """The note column starts at the same terminal cell whatever the language."""
    notes = {"chat": "ollama:llama3.2", "prompt": "@explain, @commit, …"}
    for language in ("en", "hi"):
        for c in make_home(home_mod, language, "ollama:llama3.2").main_choices():
            note = notes.get(getattr(c, "value", None))
            if note:
                assert cell_len(c.title[: c.title.index(note)]) == 26, (language, c.title)


def test_hindi_menu_titles_fit_the_note_column(home_mod):
    for c in make_home(home_mod, "hi", "ollama:llama3.2").main_choices():
        if str(getattr(c, "value", "")).strip():
            assert cell_len(c.title.split("  ")[0]) <= 26, c.title


def test_picker_hint_is_translated(home_mod):
    set_language("hi")
    assert has_devanagari(t("picker.hint"))
    assert "ctrl+c" in t("picker.hint")  # key names stay English


def render_header(home_mod, console_at, width, language, model=""):
    console = console_at(width)
    make_home(home_mod, language, model).header()
    return console.export_text(styles=False, clear=False).splitlines()


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("language", ["en", "hi"])
@pytest.mark.parametrize("model", ["", "ollama:llama3.2"])
def test_header_fits_and_borders_line_up(home_mod, console_at, width, language, model):
    lines = render_header(home_mod, console_at, width, language, model)
    box = [line for line in lines if line[:1] in "┌│└"]  # the table; the tagline may wrap at 40
    assert box, lines
    assert all(cell_len(line) <= min(width, CAP) for line in lines), lines
    # Top border, rows and bottom border all end in the same cell: the table did not break.
    assert len({cell_len(line.rstrip()) for line in box}) == 1, box


@pytest.mark.parametrize("width", WIDTHS)
def test_hindi_header_shows_hindi_labels_and_state(home_mod, console_at, width):
    text = "\n".join(render_header(home_mod, console_at, width, "hi", "ollama:llama3.2"))
    assert hi.MESSAGES["home.header.default_model"] in text  # priority 0: shown even at 40
    assert ["ollama", "llama3.2"][1] in text
    if width >= 80:
        assert hi.MESSAGES["home.state.ready"] in text
        assert hi.MESSAGES["home.header.today"] in text


def test_header_state_keeps_its_colour_when_translated(home_mod, console_at):
    console = console_at(120)
    make_home(home_mod, "hi", "ollama:llama3.2").header()
    ansi = console.export_text(styles=True, clear=False)
    ready = hi.MESSAGES["home.state.ready"]
    start = ansi.index(ready)
    assert "\x1b[" in ansi[max(0, start - 40) : start]  # an escape code right before the word


def test_len_would_be_the_wrong_ruler_for_hindi():
    """Why these tests use cell_len: Hindi has more characters than terminal cells."""
    text = hi.MESSAGES["home.header.default_model"]
    assert len(text) > cell_len(text)
    assert cell_len("ल" * 5) == 5  # base consonants take one cell each


def test_first_run_screen_in_hindi(home_mod, console_at, monkeypatch):
    console = console_at(80)
    home = make_home(home_mod, "hi")
    monkeypatch.setattr(home_mod, "select", lambda message, choices, **k: home_mod.EXIT)
    asked = []
    monkeypatch.setattr(home, "_keys_add", lambda: asked.append(True))
    home.run()
    out = console.export_text(styles=False, clear=False)
    assert hi.MESSAGES["home.header.state"] in out
    assert "Groq" in out and has_devanagari(out)
    assert hi.MESSAGES["home.bye"] in out
    assert asked  # the first-run flow still starts


def test_home_question_is_translated(home_mod, monkeypatch):
    asked = []

    def fake_select(message, choices, **k):
        asked.append(message)
        return home_mod.EXIT

    monkeypatch.setattr(home_mod, "select", fake_select)
    home = make_home(home_mod, "hi", "ollama:llama3.2")
    home.run()
    assert asked == [hi.MESSAGES["home.menu.question"]]

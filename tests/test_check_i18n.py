"""scripts/check_i18n.py: finds untranslated keys and unwrapped strings."""

import ast
import importlib.util
from pathlib import Path

import pytest

from kunji import i18n
from kunji.locales import en, hi

_path = Path(__file__).resolve().parent.parent / "scripts" / "check_i18n.py"
_spec = importlib.util.spec_from_file_location("check_i18n", _path)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


def scan(source, rel="kunji/home.py"):
    scanner = check.Scanner(rel, source.splitlines())
    scanner.visit(ast.parse(source))
    return scanner


def test_the_repository_passes():
    assert check.main([]) == 0


def test_catalogs_agree_today():
    assert check.check_catalogs() == []


def test_missing_translation_is_reported(monkeypatch):
    partial = {k: v for k, v in hi.MESSAGES.items() if k != "home.bye"}
    monkeypatch.setitem(i18n.LANGUAGES, "hi", ("हिन्दी", partial))
    assert check.check_catalogs() == ["[hi] untranslated: home.bye"]


def test_stale_key_empty_text_and_field_mismatch_are_reported(monkeypatch):
    bad = dict(hi.MESSAGES)
    bad["home.gone"] = "x"
    bad["home.bye"] = "  "
    bad["home.menu.upgrade_note"] = "{versoin} तैयार है"
    monkeypatch.setitem(i18n.LANGUAGES, "hi", ("हिन्दी", bad))
    errors = "\n".join(check.check_catalogs())
    assert "not in English" in errors and "home.gone" in errors
    assert "empty: home.bye" in errors
    assert "home.menu.upgrade_note: fields ['versoin'] differ from English ['version']" in errors


def test_unwrapped_string_in_a_converted_screen_is_an_error():
    source = "class Home:\n    def header(self):\n        hint('Welcome back')\n"
    scanner = scan(source)
    [(line, scope, text)] = scanner.unwrapped
    assert (line, scope, text) == (3, "Home.header", "Welcome back")
    assert check.converted("kunji/home.py", scope)


def test_the_same_string_elsewhere_is_only_a_todo():
    scanner = scan("class Home:\n    def do_usage(self):\n        hint('Welcome back')\n")
    [(_, scope, _)] = scanner.unwrapped
    assert not check.converted("kunji/home.py", scope)


@pytest.mark.parametrize(
    "call",
    [
        "choice('Start a new chat', 'chat')",
        "hint(f'Hello {name}')",
        "error('Failed', 'Try again')",
        "select('Which?', [])",
        "Strip([('Provider', 'x')])",
        "console.print('Bye')",
        "hint('a' + 'Part two')",
        "console.print(Text('Goodbye'))",
        "console.print(Text('Goodbye', style='k.dim'))",
        "Text.from_markup('[b]Goodbye[/b]')",
        "Text.assemble(('Goodbye', 'k.dim'))",
        "console.print(Panel('Goodbye'))",
        "console.print(Panel(t('home.bye'), title='Goodbye'))",
        "console.print(Rule('Goodbye'))",
    ],
)
def test_user_facing_calls_are_scanned(call):
    assert scan(f"def f(name=1):\n    {call}\n").unwrapped


@pytest.mark.parametrize(
    "call",
    [
        "hint(t('home.bye'))",
        "choice(t('home.menu.settings'), 'settings')",
        "hint('  ' + t('home.welcome'))",
        "Text('x', style='k.dim')",
        "console.print(Text(t('home.bye'), style='k.dim'))",
        "console.print(Panel(t('home.bye'), title=t('home.bye'), border_style='k.dim'))",
        "Text.from_markup(t('home.bye'))",
        "hint('—')",
        "choice(t('home.menu.exit'), EXIT)",
        "hint('Welcome')  # i18n: ignore",
        "log('Plain English for developers')",
    ],
)
def test_wrapped_ignored_and_other_strings_are_not_flagged(call):
    assert scan(f"def f():\n    {call}\n").unwrapped == []


def test_t_calls_must_use_known_plain_keys():
    scanner = scan("t('home.bye')\nt(name)\nt('no.such.key')\n")
    assert scanner.keys_used == [(1, "home.bye"), (2, None), (3, "no.such.key")]
    keys = {k for _, k in scanner.keys_used if isinstance(k, str)}
    assert "no.such.key" not in en.MESSAGES and "home.bye" in keys & en.MESSAGES.keys()


def test_a_bad_key_in_real_code_fails_the_run(monkeypatch, capsys):
    monkeypatch.setitem(en.MESSAGES, "home.extra", "never used")
    monkeypatch.setitem(hi.MESSAGES, "home.extra", "कभी नहीं")
    assert check.main([]) == 1
    assert "English key never used by t(): home.extra" in capsys.readouterr().out


def test_list_shows_the_work_left(capsys):
    assert check.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert "todo kunji/chat.py:" in out and "todo kunji/home.py:" in out

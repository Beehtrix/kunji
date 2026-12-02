"""Translatable CLI text: a small dict-based catalog.

    from kunji.i18n import t
    hint(t("home.welcome"))
    t("home.menu.upgrade_note", version="1.2.3")

Each language is a plain Python dict in `kunji/locales/<code>.py` that maps a stable key to the
text. English (`en.py`) is the source of truth and the fallback: a key that is missing from the
chosen language shows the English text, and a key that is missing everywhere shows the key itself,
so a gap in a translation never crashes kunji or leaves a blank line.

Why not gettext: a catalog needs a compile step (`.po` to `.mo`), extra data files that
PyInstaller must be told to bundle, and a lookup of the `.mo` files at run time. Dicts are
ordinary imports, so they work unchanged from source, from a wheel and inside the standalone
binary, and `scripts/check_i18n.py` can check them with nothing but the standard library.

What is translated: menus, hints, labels and messages. What is not: command names, flags,
config keys, `provider:model` names and the word "kunji", which stay English everywhere.
"""

from __future__ import annotations

import string
from collections.abc import Mapping

from kunji.locales import en, hi

DEFAULT_LANGUAGE = "en"

# code -> (name in its own script, catalog). Add a language by adding a module and a row here.
LANGUAGES: dict[str, tuple[str, Mapping[str, str]]] = {
    "en": ("English", en.MESSAGES),
    "hi": ("हिन्दी", hi.MESSAGES),
}

_current = DEFAULT_LANGUAGE


def resolve_language(code: object) -> str:
    """The language to use for `code`; anything unknown or invalid means English."""
    if isinstance(code, str) and code.strip().lower() in LANGUAGES:
        return code.strip().lower()
    return DEFAULT_LANGUAGE


def set_language(code: object) -> str:
    """Switch the language for the rest of the process. Returns the code now in use."""
    global _current
    _current = resolve_language(code)
    return _current


def current_language() -> str:
    return _current


def placeholders(template: str) -> set[str]:
    """Names used in `{name}` fields of a message, e.g. {"version"} for "{version} is ready"."""
    return {name for _, name, _, _ in string.Formatter().parse(template) if name}


def t(key: str, **values: object) -> str:
    """The text for `key` in the current language, with `{name}` fields filled from `values`."""
    english = en.MESSAGES.get(key)
    template = LANGUAGES[_current][1].get(key, english)
    if template is None:
        return key
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        # A broken translation (wrong or missing field) must not break the screen.
        return (english or key).format(**values) if english else key

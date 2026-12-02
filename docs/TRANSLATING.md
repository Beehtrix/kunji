# Translating kunji

kunji's own text (menus, hints, labels, messages) can be shown in another language with
`display.language`. Today the languages are `en` and `hi` (Hindi), and only the **home menu** is
translated. Other screens follow one at a time.

## How it works

- `src/kunji/i18n.py` has `t("key", name=value)`. It looks the key up in the chosen language and
  falls back to English, then to the key itself, so a gap never crashes kunji.
- Each language is a plain dict in `src/kunji/locales/<code>.py`. `en.py` is the source of truth.
- `display.language` is applied when the config is loaded and by `kunji config set`.

**Why a dict and not `gettext`:** gettext needs a compile step (`.po` to `.mo`), data files that
PyInstaller must bundle, and a run-time file lookup. Dicts are ordinary imports, so they work from
source, from a wheel and inside the standalone binary, and the check script needs nothing but the
standard library. The cost is that keys are names (`home.menu.settings`), not the English text, and
plural forms are written as separate keys.

## What stays English

Commands, flags, config keys, `provider:model` names and the word "kunji". Keep key names such as
`ctrl+c` and `enter` as they are.

## Translate another screen

1. Replace each literal with `t("screen.part.name")`, and add the English text to `locales/en.py`.
   Put changing values in `{fields}`; do not build sentences by joining pieces.
2. Add the Hindi text to `locales/hi.py` with the same fields. Reuse the words in
   `site-src/pages/*.hi.html` ("चैट", "मॉडल", "प्रोवाइडर", "प्रॉम्प्ट", "बजट").
3. Add the screen to `CONVERTED` in `scripts/check_i18n.py`, then run
   `python scripts/check_i18n.py` (add `--list` to see what is still unwrapped). It fails on an
   untranslated key, a mismatched `{field}`, an unknown `t()` key, an unused key, and a literal in a
   converted screen that is not wrapped. Add `# i18n: ignore` to a literal that must stay.
4. Pad and cut by display width (`rich.cells.cell_len`), never `len()`.
5. Add width tests like the header tests in `tests/test_i18n.py`.

## Width

Rich lays text out in terminal cells: a Devanagari consonant is one cell, and vowel signs, nasal
marks and the virama are zero cells. So `len("डिफ़ॉल्ट")` is larger than the width it takes.
Terminals that shape a conjunct (क्ष) into one cell can draw it narrower than Rich assumed, which
shifts a right-hand border by a cell or two but does not wrap. Tests measure with `cell_len`.

Adding a language: new `locales/<code>.py`, one row in `i18n.LANGUAGES`, and the code in the
`display.language` check in `config.validate_setting`.

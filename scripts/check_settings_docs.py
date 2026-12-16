"""Fail when a setting in the Settings form is missing from the configuration docs.

    python scripts/check_settings_docs.py

Every `Setting` in `src/kunji/settings_schema.py` must appear in:
  - docs/CONFIG.md: as a key inside its [section] in the first ```toml block
  - docs-site/src/content/docs/reference/configuration.md: as `section.key` in the settings table

Exit code 0 when everything is documented, 1 when something is missing.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from kunji.settings_schema import SETTINGS  # noqa: E402

CONFIG_MD = ROOT / "docs" / "CONFIG.md"
REFERENCE_MD = ROOT / "docs-site" / "src" / "content" / "docs" / "reference" / "configuration.md"


def schema_keys() -> list[str]:
    return [s.field.key for s in SETTINGS]


def _toml_block(text: str) -> dict:
    match = re.search(r"```toml\n(.*?)```", text, re.S)
    if not match:
        return {}
    try:
        return tomllib.loads(match.group(1))
    except tomllib.TOMLDecodeError:
        return {}


def missing_from_config_md(text: str, keys: list[str]) -> list[str]:
    """Keys not set in the example config.toml of docs/CONFIG.md."""
    data = _toml_block(text)
    out = []
    for key in keys:
        node = data
        for part in key.split("."):
            node = node.get(part) if isinstance(node, dict) else None
            if node is None:
                break
        if node is None:
            out.append(key)
    return out


def missing_from_reference(text: str, keys: list[str]) -> list[str]:
    """Keys not named as `section.key` in the configuration reference page."""
    return [key for key in keys if f"`{key}`" not in text]


def check() -> list[str]:
    keys = schema_keys()
    problems = []
    for key in missing_from_config_md(CONFIG_MD.read_text(encoding="utf-8"), keys):
        problems.append(f"{key}: not in the example config.toml of {CONFIG_MD.relative_to(ROOT)}")
    for key in missing_from_reference(REFERENCE_MD.read_text(encoding="utf-8"), keys):
        problems.append(f"{key}: not in the table of {REFERENCE_MD.relative_to(ROOT)}")
    return problems


def main() -> int:
    problems = check()
    if problems:
        print("Settings missing from the configuration docs:")
        for line in problems:
            print(f"  {line}")
        print("Add each one to docs/CONFIG.md and the docs-site configuration reference.")
        return 1
    print(f"OK: all {len(schema_keys())} settings are documented.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

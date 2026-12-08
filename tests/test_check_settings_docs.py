"""scripts/check_settings_docs.py: every setting in the Settings form is documented."""

import importlib.util
from pathlib import Path

_path = Path(__file__).resolve().parent.parent / "scripts" / "check_settings_docs.py"
_spec = importlib.util.spec_from_file_location("check_settings_docs", _path)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

CONFIG = """\
```toml
[display]
currency = "USD"
```
"""


def test_the_repository_passes():
    assert check.check() == []
    assert check.main() == 0


def test_schema_keys_are_listed():
    keys = check.schema_keys()
    assert "display.currency" in keys
    assert "network.catalog" in keys


def test_config_md_reports_missing_keys():
    missing = check.missing_from_config_md(CONFIG, ["display.currency", "display.theme"])
    assert missing == ["display.theme"]


def test_config_md_without_a_toml_block_reports_everything():
    assert check.missing_from_config_md("no code here", ["chat.history"]) == ["chat.history"]


def test_reference_reports_missing_keys():
    page = "| `display.currency` | `USD` | Currency |"
    assert check.missing_from_reference(page, ["display.currency", "chat.history"]) == [
        "chat.history"
    ]


def test_reference_needs_the_exact_key():
    # `display.usd_rate` must not be satisfied by `display.usd_rate_extra`
    assert check.missing_from_reference("`display.usd_rate_extra`", ["display.usd_rate"]) == [
        "display.usd_rate"
    ]


def test_a_new_undocumented_setting_fails(monkeypatch, capsys):
    monkeypatch.setattr(check, "schema_keys", lambda: ["display.currency", "chat.brand_new"])
    assert check.main() == 1
    assert "chat.brand_new" in capsys.readouterr().out

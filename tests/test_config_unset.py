"""`kunji config unset` removes an override so the setting falls back to its default."""

import tomllib

import pytest
from typer.testing import CliRunner

from kunji.cli import app
from kunji.config import DEFAULTS, Config, config_path

runner = CliRunner()


def _run(*args: str):
    return runner.invoke(app, ["config", *args])


def _file() -> dict:
    return tomllib.loads(config_path().read_text(encoding="utf-8"))


def _in_file(key: str) -> bool:
    node = _file()
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return True


def _default(key: str):
    node = DEFAULTS
    for part in key.split("."):
        node = node[part]
    return node


@pytest.mark.parametrize(
    ("key", "raw", "expected"),
    [
        ("chat.history", "false", False),
        ("network.timeout", "45", 45),
        ("network.connect_timeout", "2.5", 2.5),
        ("display.currency", "INR", "INR"),
        ("display.usd_rate", "83.5", 83.5),
        ("updates.check", "off", False),
        ("default_model", "openai/gpt-4o", "openai/gpt-4o"),
        ("fallback", '["a/b", "c/d"]', ["a/b", "c/d"]),
    ],
)
def test_unset_restores_default(key, raw, expected):
    default = _default(key)
    assert expected != default

    result = _run("set", key, raw)
    assert result.exit_code == 0, result.output
    assert Config.load().get(key) == expected
    assert _in_file(key)
    assert _run("get", key).exit_code == 0

    result = _run("unset", key)
    assert result.exit_code == 0, result.output
    assert "Removed" in result.output
    assert not _in_file(key)
    assert Config.load().get(key) == default


def test_default_visible_through_config_show_after_unset():
    _run("set", "display.currency", "INR")
    assert "INR" in _run("show").output
    _run("unset", "display.currency")
    shown = _run("show").output
    assert "INR" not in shown
    assert "USD" in shown


def test_unset_leaves_other_keys_intact():
    _run("set", "network.timeout", "45")
    _run("set", "network.connect_timeout", "3")
    _run("set", "chat.history", "false")
    _run("set", "display.currency", "EUR")

    assert _run("unset", "network.timeout").exit_code == 0

    cfg = Config.load()
    assert cfg.get("network.timeout") == _default("network.timeout")
    assert cfg.get("network.connect_timeout") == 3
    assert cfg.get("chat.history") is False
    assert cfg.get("display.currency") == "EUR"
    assert "timeout" not in _file()["network"]
    assert _file()["network"]["connect_timeout"] == 3


def test_unset_then_set_again():
    _run("set", "display.currency", "INR")
    result = _run("unset", "display.currency")
    assert result.exit_code == 0
    assert not _in_file("display.currency")
    assert Config.load().get("display.currency") == _default("display.currency")
    _run("set", "display.currency", "GBP")
    assert Config.load().get("display.currency") == "GBP"


def test_unset_twice_is_harmless():
    _run("set", "network.timeout", "45")
    assert "Removed" in _run("unset", "network.timeout").output
    again = _run("unset", "network.timeout")
    assert again.exit_code == 0
    assert Config.load().get("network.timeout") == _default("network.timeout")


def test_unset_never_set_key_without_config_file():
    assert not config_path().exists()
    result = _run("unset", "display.currency")
    assert result.exit_code == 0
    assert Config.load().get("display.currency") == "USD"


def test_unset_unknown_key_is_a_no_op():
    _run("set", "display.currency", "INR")
    result = _run("unset", "nonsense.key")
    assert result.exit_code == 0
    assert "was not set" in result.output
    assert Config.load().get("display.currency") == "INR"


def test_unset_unknown_leaf_under_known_section_is_a_no_op():
    result = _run("unset", "display.nonsense")
    assert result.exit_code == 0
    assert "was not set" in result.output
    assert Config.load().get("display") == DEFAULTS["display"]


def test_unset_whole_section_restores_all_its_defaults():
    _run("set", "network.timeout", "45")
    _run("set", "network.catalog", "false")
    result = _run("unset", "network")
    assert result.exit_code == 0
    assert "network" not in _file()
    assert Config.load().get("network") == DEFAULTS["network"]


def test_unset_dotted_key_added_under_empty_section():
    _run("set", "budget.daily.openai", "5")
    assert Config.load().get("budget.daily.openai") == 5
    assert _run("unset", "budget.daily.openai").exit_code == 0
    assert Config.load().get("budget.daily.openai") is None
    assert Config.load().get("budget.daily") == {}

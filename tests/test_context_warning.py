"""Warn once when a chat nears the model's context window (75%)."""

import json
import time

import pytest

from kunji import catalog
from kunji.catalog import Catalog
from kunji.chat import ChatSession, fmt_tokens
from kunji.config import Config, cache_dir
from kunji.engine import TurnResult
from kunji.providers import BUILTIN, Message
from kunji.providers.base import Usage

REF = "anthropic:claude-sonnet-4-5"
OPENROUTER_DATA = {
    "data": [
        {
            "id": "anthropic/claude-sonnet-4-5",
            "context_length": 200000,
            "pricing": {"prompt": "0.000003", "completion": "0.000015"},
        },
        {"id": "x/no-context", "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
        {"id": "x/bad-context", "context_length": "lots", "pricing": {"prompt": "0"}},
        {"id": "x/zero-context", "context_length": 0, "pricing": {"prompt": "0"}},
    ]
}


def _write_openrouter(blob_extra, age=0):
    path = cache_dir() / "openrouter_prices.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = {"fetched_at": time.time() - age, "prices": {"anthropic/claude-sonnet-4-5": [3, 15]}}
    path.write_text(json.dumps({**blob, **blob_extra}))


def _session(context=200000, limits=None, ref=REF):
    if context is not None:
        _write_openrouter({"context": {"anthropic/claude-sonnet-4-5": context}})
    cfg = Config.load()
    cfg.set("default_model", ref)
    if limits is not None:
        cfg.set("context_limits", limits)
    return ChatSession(cfg)


def _answer(session, input_tokens, output_tokens=100, estimated=False, text="ok"):
    result = TurnResult(
        BUILTIN["anthropic"],
        session.model,
        text,
        Usage(input_tokens, output_tokens, estimated=estimated),
        0.0,
        0.1,
    )
    session._answer_with_fallback = lambda: result


def _out(console):
    return console.export_text(styles=False, clear=False)


def test_fmt_tokens_rounds():
    assert [fmt_tokens(n) for n in (0, 999, 1000, 110_400, 199_600, 1_000_000, 1_048_576)] == [
        "0",
        "999",
        "1k",
        "110k",
        "200k",
        "1M",
        "1M",
    ]
    assert fmt_tokens(2_500_000) == "2.5M"


def test_parse_openrouter_context_skips_missing_and_invalid():
    assert catalog._parse_openrouter_context(OPENROUTER_DATA) == {
        "anthropic/claude-sonnet-4-5": 200000
    }
    assert catalog._parse_openrouter_context(None) == {}


def test_refresh_stores_context_next_to_prices(monkeypatch):
    monkeypatch.setattr(catalog, "_fetch_json", lambda url, timeout=6.0: OPENROUTER_DATA)
    cfg = Config(path=cache_dir() / "c.toml", data={"network": {"catalog": True}})
    catalog.refresh(cfg, force=True)
    blob = json.loads((cache_dir() / "openrouter_prices.json").read_text())
    assert blob["context"] == {"anthropic/claude-sonnet-4-5": 200000}
    assert blob["prices"]["anthropic/claude-sonnet-4-5"] == [3.0, 15.0]  # price format unchanged
    assert Catalog(cfg).context_for("anthropic", "claude-sonnet-4-5", "anthropic") == 200000


def test_refresh_refetches_fresh_cache_without_context(monkeypatch):
    _write_openrouter({})  # written by an older kunji, still fresh
    calls = []

    def fetch(url, timeout=6.0):
        calls.append(url)
        return OPENROUTER_DATA

    monkeypatch.setattr(catalog, "_fetch_json", fetch)
    cfg = Config(path=cache_dir() / "c.toml", data={"network": {"catalog": True}})
    catalog.refresh(cfg)
    assert any("openrouter" in u for u in calls)
    assert "context" in json.loads((cache_dir() / "openrouter_prices.json").read_text())
    calls.clear()
    catalog.refresh(cfg)  # now complete and fresh: no OpenRouter fetch
    assert not any("openrouter" in u for u in calls)


def test_old_cache_without_context_still_loads_prices():
    _write_openrouter({})
    cat = Catalog(Config.load())
    assert cat.price_for("anthropic", "claude-sonnet-4-5", "anthropic").input == 3
    assert cat.context_for("anthropic", "claude-sonnet-4-5", "anthropic") is None


def test_context_lookup_normalizes_and_ignores_garbage():
    _write_openrouter({"context": {"anthropic/claude-sonnet-4.5": 200000, "a/b": "x", "a/c": -5}})
    cat = Catalog(Config.load())
    assert cat.context_for("anthropic", "claude-sonnet-4-5", "anthropic") == 200000
    assert cat.context_for("anthropic", "a", "a") is None
    assert cat.context_for("ollama", "llama", None) is None


def test_override_wins_and_bad_override_is_ignored():
    cfg = Config.load()
    _write_openrouter({"context": {"anthropic/claude-sonnet-4-5": 200000}})
    cfg.set("context_limits", {REF: 50000})
    assert Catalog(cfg).context_for("anthropic", "claude-sonnet-4-5", "anthropic") == 50000
    cfg.set("context_limits", {REF: -1})
    assert Catalog(cfg).context_for("anthropic", "claude-sonnet-4-5", "anthropic") == 200000
    cfg.set("context_limits", {"ollama:llama": 8192})
    assert Catalog(cfg).context_for("ollama", "llama") == 8192


def test_warns_at_75_percent_once(console_at):
    console = console_at(80)
    session = _session(context=140_000)
    _answer(session, 109_900, 100)
    session.send("first")
    assert "limit" not in _out(console)  # nothing known yet: the first message is tiny
    session.send("second")  # history is now ~110k real tokens plus this message
    text = " ".join(_out(console).split())
    assert (
        "! This chat is ~110k tokens; claude-sonnet-4-5's limit is ~140k. /new starts fresh."
        in text
    )
    assert "/model" in text
    session.send("third")
    assert _out(console).count("limit is") == 1


def test_no_warning_below_threshold(console_at):
    console = console_at(80)
    session = _session()
    _answer(session, 149_000, 800)  # 149,800 of 200,000 is just under 75%
    session.send("first")
    session.send("second")
    assert "limit is" not in _out(console)


def test_warning_exactly_at_threshold(console_at):
    console = console_at(80)
    session = _session()
    _answer(session, 149_000, 1000)
    session.send("first")
    session.messages.append(Message("user", "x" * 8))  # +2 estimated tokens: past 150,000
    session.send("second", already_added=True)
    assert "limit is ~200k" in " ".join(_out(console).split())


def test_no_warning_when_limit_unknown(console_at):
    console = console_at(80)
    session = _session(context=None)
    _answer(session, 900_000, 100)
    session.send("first")
    session.send("second")
    assert "limit is" not in _out(console)


def test_override_changes_when_warning_fires(console_at):
    console = console_at(80)
    session = _session(limits={REF: 100_000})
    _answer(session, 80_000, 100)
    session.send("first")
    session.send("second")
    assert "limit is ~100k" in " ".join(_out(console).split())


def test_estimates_history_without_real_usage(console_at):
    console = console_at(80)
    session = _session(context=1000)
    _answer(session, 0, 0, estimated=True)
    session.messages.append(Message("user", "word " * 700))  # ~875 estimated tokens
    session.send("again", already_added=True)
    assert session.known_tokens is None
    assert "limit is ~1k" in " ".join(_out(console).split())


def test_reasoning_tokens_are_not_counted_as_history():
    session = _session()
    result = TurnResult(
        BUILTIN["anthropic"],
        session.model,
        "ok",
        Usage(1000, 500, reasoning_tokens=400),
        0.0,
        0.1,
    )
    session._answer_with_fallback = lambda: result
    session.send("hi")
    assert session.known_tokens == 1100


def test_new_resets_the_warning(console_at):
    console = console_at(80)
    session = _session()
    _answer(session, 190_000, 100)
    session.send("first")
    session.send("second")
    assert _out(console).count("limit is") == 1
    session.command("/new")
    assert session.known_tokens is None
    session.send("fresh start")  # small chat again: no warning
    assert _out(console).count("limit is") == 1
    _answer(session, 190_000, 100)
    session.send("big again")
    session.send("and again")
    assert _out(console).count("limit is") == 2


def test_switching_to_a_smaller_model_warns_again(console_at, monkeypatch):
    console = console_at(80)
    session = _session()
    _answer(session, 160_000, 100)
    session.send("first")
    session.send("second")
    assert _out(console).count("limit is") == 1
    _write_openrouter(
        {"context": {"anthropic/claude-sonnet-4-5": 200000, "anthropic/small": 128000}}
    )
    session.catalog = Catalog(session.cfg)
    session.model = "small"
    session.send("third")
    assert "small's limit is ~128k" in " ".join(_out(console).split())


@pytest.mark.parametrize("width", [40, 80, 140])
def test_warning_renders_at_widths(console_at, width):
    console = console_at(width)
    session = _session()
    _answer(session, 170_000, 100)
    session.send("first")
    session.send("second")
    text = " ".join(_out(console).split())
    assert "limit is ~200k" in text and "/new starts fresh." in text
    assert all(len(line) <= width for line in _out(console).splitlines())

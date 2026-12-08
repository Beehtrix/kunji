"""Warn once when a chat nears the model's context window (75%)."""

import json
import time

import pytest

from kunji import catalog, chat, checkin
from kunji.catalog import Catalog
from kunji.chat import ChatSession, fmt_tokens
from kunji.config import Config, cache_dir
from kunji.engine import TurnResult
from kunji.providers import BUILTIN, Message, ProviderError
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


@pytest.fixture(autouse=True)
def _no_background_threads(monkeypatch):
    # ChatSession starts a PyPI update check and a catalog refresh on background threads. A
    # refresh left over from an earlier test can rewrite this test's cache file late and drop
    # the context sizes these tests set, so keep both off.
    monkeypatch.setattr(checkin, "check_updates_in_background", lambda cfg: None)
    monkeypatch.setattr(chat, "refresh_in_background", lambda cfg: None)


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
    monkeypatch.setattr(
        catalog, "_fetch_json", lambda url, timeout=6.0, proxy=None: OPENROUTER_DATA
    )
    cfg = Config(path=cache_dir() / "c.toml", data={"network": {"catalog": True}})
    catalog.refresh(cfg, force=True)
    blob = json.loads((cache_dir() / "openrouter_prices.json").read_text())
    assert blob["context"] == {"anthropic/claude-sonnet-4-5": 200000}
    assert blob["prices"]["anthropic/claude-sonnet-4-5"] == [3.0, 15.0]  # price format unchanged
    assert Catalog(cfg).context_for("anthropic", "claude-sonnet-4-5", "anthropic") == 200000


def test_refresh_refetches_fresh_cache_without_context(monkeypatch):
    _write_openrouter({})  # written by an older kunji, still fresh
    calls = []

    def fetch(url, timeout=6.0, proxy=None):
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


def test_failed_migration_refetch_is_not_repeated_within_the_period(monkeypatch):
    _write_openrouter({})
    calls = []

    def fetch(url, timeout=6.0, proxy=None):
        calls.append(url)
        raise OSError("offline")

    monkeypatch.setattr(catalog, "_fetch_json", fetch)
    cfg = Config(path=cache_dir() / "c.toml", data={"network": {"catalog": True}})
    catalog.refresh(cfg)
    assert any("openrouter" in u for u in calls)
    calls.clear()
    catalog.refresh(cfg)
    Catalog(cfg)
    assert not any("openrouter" in u for u in calls)
    blob = json.loads((cache_dir() / "openrouter_prices.json").read_text())
    assert blob["prices"]["anthropic/claude-sonnet-4-5"] == [3, 15]  # old cache intact
    blob["context_attempt_at"] -= 2 * catalog.CACHE_TTL_SECONDS  # a period later: try again
    (cache_dir() / "openrouter_prices.json").write_text(json.dumps(blob))
    catalog.refresh(cfg)
    assert any("openrouter" in u for u in calls)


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
    session.messages.append(Message("user", "word " * 900))  # ~830 estimated tokens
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
    # The 160k count came from another model, so "small" is judged on an estimate.
    session.messages.append(Message("user", "x" * 500_000))
    session.send("third")
    assert "small's limit is ~128k" in " ".join(_out(console).split())


def test_count_from_another_model_is_not_reused():
    session = _session()
    _answer(session, 160_000, 100)
    session.send("hi")
    assert session.conversation_tokens(REF) == 160_100
    other = session.conversation_tokens("anthropic:other")
    assert other < 1000  # estimated from the short history, not the 160k count
    session.forget_token_count()
    assert session.known_ref is None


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


def test_fmt_tokens_boundaries():
    assert fmt_tokens(950_000) == "950k"
    assert fmt_tokens(999_499) == "999k"
    assert fmt_tokens(999_500) == "1M"
    assert fmt_tokens(1_049_999) == "1M"
    assert fmt_tokens(1_050_000) == "1.1M"


def test_fmt_tokens_survives_absurd_values():
    huge = int("9" * 400)
    assert fmt_tokens(huge) == fmt_tokens(10**12)
    assert fmt_tokens(-5) == "0"


def test_absurd_provider_token_counts_do_not_crash(console_at):
    console = console_at(80)
    session = _session()
    _answer(session, int("7" * 400), int("3" * 400))
    session.send("first")
    session.send("second")
    assert "limit is ~200k" in " ".join(_out(console).split())


@pytest.mark.parametrize(
    "value, expected",
    [
        (int("9" * 400), None),
        (10**13, None),
        (200_000, 200_000),
        (200000.0, 200_000),
        ("128000", 128_000),
        ("128000.0", 128_000),
        (1.5, None),
        ("1.5", None),
        (200000.5, None),
        (1e400, None),
        (float("inf"), None),
        (True, None),
        (0, None),
    ],
)
def test_positive_int_never_overflows(value, expected):
    assert catalog._positive_int(value) == expected


def test_huge_cached_context_does_not_break_startup():
    _write_openrouter({"context": {"anthropic/claude-sonnet-4-5": int("9" * 400)}})
    cat = Catalog(Config.load())
    assert cat.context_for("anthropic", "claude-sonnet-4-5", "anthropic") is None


def test_context_appears_after_a_late_refresh():
    cfg = Config.load()
    cat = Catalog(cfg)  # first run: no cache yet
    assert cat.context_for("anthropic", "claude-sonnet-4-5", "anthropic") is None
    _write_openrouter({"context": {"anthropic/claude-sonnet-4-5": 200000}})
    assert cat.context_for("anthropic", "claude-sonnet-4-5", "anthropic") == 200000


def test_first_chat_warns_once_the_background_download_lands(console_at):
    console = console_at(80)
    session = _session(context=None)
    _answer(session, 170_000, 100)
    session.send("first")
    session.send("second")
    assert "limit is" not in _out(console)
    _write_openrouter({"context": {"anthropic/claude-sonnet-4-5": 200000}})
    session.send("third")
    assert "limit is ~200k" in " ".join(_out(console).split())


def test_changing_the_system_prompt_drops_the_real_count():
    session = _session()
    _answer(session, 1000, 100)
    session.send("hello")
    assert session.known_tokens == 1100
    session.command("/system " + "be very detailed " * 250)
    assert session.known_tokens is None
    assert session.conversation_tokens() >= 800  # estimated again, including the new prompt


def test_clear_and_retry_drop_the_real_count(monkeypatch):
    session = _session()
    _answer(session, 1000, 100)
    session.send("hello")
    assert session.known_tokens == 1100
    monkeypatch.setattr(session, "send", lambda *a, **k: True)
    session.command("/retry")
    assert session.known_tokens is None
    session.known_tokens, session.known_messages = 5, 1
    session.command("/clear")
    assert session.known_tokens is None and session.known_messages == 0


def test_fallback_model_with_smaller_window_warns(console_at, monkeypatch):
    console = console_at(80)
    session = _session(limits={"groq:llama-3.3-70b-versatile": 64000})
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    session.cfg.set("fallback", ["groq:llama-3.3-70b-versatile"])
    _answer(session, 80_000, 100)
    session.send("first")
    session.send("second")  # ~80k of 200k: fine for the primary
    assert "limit is" not in _out(console)
    del session._answer_with_fallback
    calls = []

    def fake_stream_turn(cfg, spec, model, *args, **kwargs):
        calls.append(f"{spec.id}:{model}")
        if spec.id == "anthropic":
            raise ProviderError("rate limited", status=429, retryable=True)
        return TurnResult(spec, model, "ok", Usage(100_000, 10), 0.0, 0.1)

    monkeypatch.setattr("kunji.chat.stream_turn", fake_stream_turn)
    session.messages.append(Message("user", "x" * 240_000))  # ~60k estimated for the fallback
    session.send("third")
    text = " ".join(_out(console).split())
    assert calls == ["anthropic:claude-sonnet-4-5", "groq:llama-3.3-70b-versatile"]
    assert "llama-3.3-70b-versatile's limit is ~64k" in text
    session.send("fourth")
    assert _out(console).count("limit is") == 1


def test_tokens_command_shows_size_context_and_price(console_at):
    console = console_at(120)
    session = _session()
    session.messages = [Message("user", "x" * 6818), Message("assistant", "y" * 6818)]
    session.command("/tokens")
    out = _out(console)
    assert "~3,000 tokens in this conversation" in out
    assert "1% of the model's context window" in out
    assert "next message input ≈ $0.0090" in out
    assert "/new starts a fresh conversation" in out


def test_tokens_command_counts_pending_attachment_and_system(console_at, tmp_path):
    from kunji import attachments

    console = console_at(120)
    session = _session()
    session.system = "s" * 400
    before = session.conversation_tokens()
    f = tmp_path / "a.txt"
    f.write_text("z" * 4000)
    session.pending = [attachments.load(str(f))]
    session.command("/tokens")
    shown = int(_out(console).split("~")[1].split(" ")[0].replace(",", ""))
    assert shown > before + 900


def test_tokens_command_empty_chat(console_at):
    console = console_at(120)
    _session().command("/tokens")
    assert "Nothing in this conversation yet." in _out(console)


def test_tokens_command_unknown_price_and_context(console_at):
    console = console_at(120)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg)
    session.messages = [Message("user", "x" * 455)]
    session.command("/tokens")
    out = _out(console)
    assert "~100 tokens in this conversation" in out
    assert "price unknown" in out
    assert "context window" not in out

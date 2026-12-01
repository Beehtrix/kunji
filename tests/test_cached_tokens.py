"""Cached and reasoning tokens: parsing, pricing and the usage ledger."""

import json
import time

import httpx
import pytest

from kunji import catalog, usage
from kunji.catalog import Catalog, Price
from kunji.config import Config, cache_dir
from kunji.engine import stream_turn
from kunji.providers import BUILTIN, Message, make_provider

# Realistic old ledger lines: no cached_in / cache_write_in / reasoning_out keys.
OLD_LEDGER = (
    '{"ts": %(ts)s, "provider": "openai", "model": "gpt-x", "in": 1000, "out": 200, '
    '"cost": 0.0035, "est": false}\n'
    '{"ts": %(ts)s, "provider": "openai", "model": "gpt-x", "in": 500, "out": 100, '
    '"cost": null, "est": true}\n'
)


def sse(*events: dict | str) -> bytes:
    lines = []
    for e in events:
        lines.append("data: " + (e if isinstance(e, str) else json.dumps(e)))
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


def _last_usage(provider_id: str, body: bytes, key: str):
    p = make_provider(
        BUILTIN[provider_id],
        api_key=key,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body)),
    )
    events = list(p.stream("m", [Message("user", "hi")]))
    return [e.usage for e in events if e.usage][-1]


# Providers ------------------------------------------------------------------------------


def test_openai_stream_reads_cached_and_reasoning_tokens():
    # stream_options.include_usage: the usage object arrives in the final chunk.
    body = sse(
        {"choices": [{"delta": {"content": "ok"}}]},
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 2006,
                "completion_tokens": 300,
                "total_tokens": 2306,
                "prompt_tokens_details": {"cached_tokens": 1920, "cache_write_tokens": 64},
                "completion_tokens_details": {"reasoning_tokens": 256},
            },
        },
        "[DONE]",
    )
    u = _last_usage("openai", body, "sk-test-123456789")
    # Totals are the provider's own numbers: cached and reasoning are subsets, not extras.
    assert (u.input_tokens, u.output_tokens) == (2006, 300)
    assert (u.cached_tokens, u.cache_write_tokens, u.reasoning_tokens) == (1920, 64, 256)


@pytest.mark.parametrize(
    "details",
    [
        {},
        {"prompt_tokens_details": None, "completion_tokens_details": None},
        {"prompt_tokens_details": {"cached_tokens": None}, "completion_tokens_details": {}},
    ],
)
def test_openai_usage_without_details_defaults_to_zero(details):
    body = sse(
        {"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 2, **details}},
        "[DONE]",
    )
    u = _last_usage("groq", body, "gsk_abcdefghijkl")
    assert (u.input_tokens, u.output_tokens) == (7, 2)
    assert (u.cached_tokens, u.cache_write_tokens, u.reasoning_tokens) == (0, 0, 0)


def test_anthropic_stream_reads_cache_read_and_write_from_message_start():
    body = "\n".join(
        [
            'data: {"type":"message_start","message":{"usage":{"input_tokens":50,'
            '"cache_read_input_tokens":1800,"cache_creation_input_tokens":248,'
            '"output_tokens":1}}}',
            "",
            'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Hi"}}',
            "",
            'data: {"type":"message_delta","usage":{"output_tokens":42}}',
            "",
            'data: {"type":"message_stop"}',
            "",
        ]
    ).encode()
    u = _last_usage("anthropic", body, "sk-ant-abcdefghijkl")
    # Anthropic's input_tokens excludes cache reads/writes: 50 + 1800 + 248 in total.
    assert u.input_tokens == 2098
    assert (u.cached_tokens, u.cache_write_tokens) == (1800, 248)
    assert u.output_tokens == 42


def test_anthropic_message_delta_may_repeat_input_counts():
    start = (
        '{"type":"message_start","message":{"usage":{"input_tokens":10,'
        '"cache_read_input_tokens":90,"cache_creation_input_tokens":0}}}'
    )
    delta = (
        '{"type":"message_delta","usage":{"input_tokens":10,"cache_read_input_tokens":90,'
        '"cache_creation_input_tokens":0,"output_tokens":5}}'
    )
    body = sse(start, delta, '{"type":"message_stop"}')
    u = _last_usage("anthropic", body, "sk-ant-abcdefghijkl")
    assert (u.input_tokens, u.cached_tokens, u.output_tokens) == (100, 90, 5)


def test_anthropic_without_cache_fields_is_unchanged():
    body = sse(
        '{"type":"message_start","message":{"usage":{"input_tokens":11}}}',
        '{"type":"message_delta","usage":{"output_tokens":3}}',
    )
    u = _last_usage("anthropic", body, "sk-ant-abcdefghijkl")
    assert (u.input_tokens, u.output_tokens, u.cached_tokens, u.cache_write_tokens) == (11, 3, 0, 0)


# Pricing --------------------------------------------------------------------------------


def test_cost_without_cached_price_prices_all_input_at_normal_rate():
    price = Price(input=2.0, output=10.0, source="t")
    # Same as before this feature: 1M in at $2 + 100k out at $10.
    assert price.cost(1_000_000, 100_000) == pytest.approx(3.0)
    assert price.cost(1_000_000, 100_000, cached_tokens=900_000, cache_write_tokens=50_000) == (
        pytest.approx(3.0)
    )


def test_cost_with_cached_price():
    price = Price(input=2.0, output=10.0, source="t", cache_read=0.2, cache_write=2.5)
    # 50k plain + 900k cached + 50k written, 100k output.
    expected = (50_000 * 2.0 + 900_000 * 0.2 + 50_000 * 2.5 + 100_000 * 10.0) / 1_000_000
    assert price.cost(1_000_000, 100_000, 900_000, 50_000) == pytest.approx(expected)
    assert expected < price.cost(1_000_000, 100_000)


def test_cost_with_only_cache_read_price_keeps_writes_at_input_rate():
    price = Price(input=2.0, output=10.0, source="t", cache_read=0.2)
    expected = (100_000 * 2.0 + 900_000 * 0.2) / 1_000_000
    assert price.cost(1_000_000, 0, 900_000, 0) == pytest.approx(expected)
    both = price.cost(1_000_000, 0, 800_000, 100_000)
    assert both == pytest.approx((100_000 * 2.0 + 800_000 * 0.2 + 100_000 * 2.0) / 1_000_000)


def test_cost_clamps_cached_counts_to_input():
    price = Price(input=1.0, output=0.0, source="t", cache_read=0.1)
    assert price.cost(100, 0, cached_tokens=500) == pytest.approx(100 * 0.1 / 1_000_000)
    assert price.cost(100, 0, cached_tokens=-5) == pytest.approx(100 / 1_000_000)


def _write_cache(name, prices):
    path = cache_dir() / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"fetched_at": time.time(), "prices": prices}))


def _cfg():
    return Config(path=cache_dir() / "test_config.toml", data={"network": {"catalog": True}})


def test_parse_openrouter_reads_cache_prices():
    data = {
        "data": [
            {
                "id": "anthropic/claude-z",
                "pricing": {
                    "prompt": "0.000003",
                    "completion": "0.000015",
                    "input_cache_read": "0.0000003",
                    "input_cache_write": "0.00000375",
                },
            },
            {"id": "openai/gpt-x", "pricing": {"prompt": "0.000001", "completion": "0.000002"}},
            {
                "id": "x/bad-cache",
                "pricing": {
                    "prompt": "0.000001",
                    "completion": "0.000002",
                    "input_cache_read": "n/a",
                },
            },
        ]
    }
    out = catalog._parse_openrouter(data)
    assert out["anthropic/claude-z"] == [3.0, 15.0, 0.3, 3.75]
    assert out["openai/gpt-x"] == [1.0, 2.0]  # unchanged shape when no cache price
    assert out["x/bad-cache"] == [1.0, 2.0]


def test_catalog_uses_openrouter_cache_prices_and_old_cache_files():
    _write_cache(
        "openrouter_prices.json",
        {
            "anthropic/claude-z": [3.0, 15.0, 0.3, 3.75],
            "openai/gpt-x": [1.0, 2.0],  # cache file written by an older kunji
            "openai/gpt-y": [1.0, 2.0, 0.5, None],
        },
    )
    cat = Catalog(_cfg())
    p = cat.price_for("anthropic", "claude-z", "anthropic")
    assert (p.cache_read, p.cache_write) == (0.3, 3.75)
    old = cat.price_for("openai", "gpt-x", "openai")
    assert (old.cache_read, old.cache_write) == (None, None)
    assert cat.price_for("openai", "gpt-y", "openai").cache_write is None
    # 1M total input of which 800k cached: 200k * 3 + 800k * 0.3
    got = cat.cost("anthropic", "claude-z", "anthropic", 1_000_000, 0, 800_000, 0)
    assert got == pytest.approx(0.6 + 0.24)
    # No cached price known: same cost as before this feature.
    assert cat.cost("openai", "gpt-x", "openai", 1_000_000, 0, 800_000, 0) == pytest.approx(1.0)


def test_user_override_can_set_cache_prices():
    cfg = _cfg()
    cfg.set("pricing", {"openai:m": {"input": 2, "output": 8, "cache_read": 0.5}})
    p = Catalog(cfg).price_for("openai", "m")
    assert (p.cache_read, p.cache_write) == (0.5, None)
    cfg.set("pricing", {"openai:m": {"input": 2, "output": 8}})
    assert Catalog(cfg).price_for("openai", "m").cache_read is None


def test_curated_catalog_accepts_optional_cache_prices():
    _write_cache("kunji_prices.json", {"groq:a": [1, 2], "groq:b": [1, 2, 0.25, 1.25]})
    cat = Catalog(_cfg())
    assert cat.price_for("groq", "a").cache_read is None
    assert cat.price_for("groq", "b").cache_read == 0.25


# Ledger ---------------------------------------------------------------------------------


def test_record_writes_breakdown_only_when_present():
    usage.record("openai", "m", 100, 10, 0.1)
    usage.record(
        "openai", "m", 100, 10, 0.1, cached_tokens=60, cache_write_tokens=5, reasoning_tokens=7
    )
    plain, rich = usage.entries()
    assert not {"cached_in", "cache_write_in", "reasoning_out"} & plain.keys()
    assert (rich["cached_in"], rich["cache_write_in"], rich["reasoning_out"]) == (60, 5, 7)
    row = usage.summary(1)[0]
    assert (row.input_tokens, row.output_tokens) == (200, 20)
    assert (row.cached_tokens, row.cache_write_tokens, row.reasoning_tokens) == (60, 5, 7)


def test_old_ledger_lines_still_load_and_summarise():
    path = usage.ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(OLD_LEDGER % {"ts": time.time()}, encoding="utf-8")
    assert len(usage.entries()) == 2
    (row,) = usage.summary(1)
    assert (row.requests, row.input_tokens, row.output_tokens) == (2, 1500, 300)
    assert (row.cached_tokens, row.cache_write_tokens, row.reasoning_tokens) == (0, 0, 0)
    assert row.cost_usd == pytest.approx(0.0035) and row.unknown_cost == 1
    assert usage.spent_today_usd() == pytest.approx(0.0035)


def test_old_and_new_lines_mix_in_one_ledger():
    path = usage.ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(OLD_LEDGER % {"ts": time.time()}, encoding="utf-8")
    usage.record("openai", "gpt-x", 100, 10, 0.001, cached_tokens=40)
    (row,) = usage.summary(1)
    assert (row.requests, row.input_tokens, row.cached_tokens) == (3, 1600, 40)


def test_usage_json_and_csv_work_with_new_ledger_lines():
    from typer.testing import CliRunner

    from kunji.cli import app

    usage.record("openai", "gpt-x", 100, 10, 0.001, cached_tokens=40, reasoning_tokens=3)
    runner = CliRunner()
    as_json = runner.invoke(app, ["usage", "--json"])
    assert as_json.exit_code == 0, as_json.output
    assert json.loads(as_json.output)["totals"]["input_tokens"] == 100
    as_csv = runner.invoke(app, ["usage", "--csv"])
    assert as_csv.exit_code == 0, as_csv.output
    header = as_csv.output.splitlines()[0]
    assert header.startswith("time,provider,model,input_tokens,output_tokens,cost_usd")
    assert runner.invoke(app, ["usage"]).exit_code == 0


# End to end -----------------------------------------------------------------------------


def test_stream_turn_prices_cached_input_and_records_breakdown(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-123456789")
    _write_cache("openrouter_prices.json", {"openai/gpt-x": [2.0, 8.0, 0.5, None]})
    body = sse(
        {"choices": [{"delta": {"content": "hi"}}]},
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 1_000_000,
                "completion_tokens": 100_000,
                "prompt_tokens_details": {"cached_tokens": 800_000},
                "completion_tokens_details": {"reasoning_tokens": 60_000},
            },
        },
        "[DONE]",
    )
    cfg = Config.load()
    result = stream_turn(
        cfg,
        BUILTIN["openai"],
        "gpt-x",
        [Message("user", "hi")],
        catalog=Catalog(cfg),
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body)),
    )
    # 200k plain * 2 + 800k cached * 0.5 + 100k out * 8 (reasoning is inside the output).
    assert result.cost_usd == pytest.approx(0.4 + 0.4 + 0.8)
    (entry,) = usage.entries()
    assert (entry["in"], entry["out"]) == (1_000_000, 100_000)
    assert (entry["cached_in"], entry["reasoning_out"]) == (800_000, 60_000)
    assert "cache_write_in" not in entry


# Malformed provider values and non-finite prices -----------------------------------------

BAD_COUNTS = ["1,920", "12.5", {"n": 1}, [3], -5, True, None, "nan", float("inf")]


@pytest.mark.parametrize("bad", BAD_COUNTS, ids=repr)
def test_openai_malformed_cache_fields_count_as_zero(bad):
    usage = {
        "prompt_tokens": 10,
        "completion_tokens": 4,
        "prompt_tokens_details": {"cached_tokens": bad, "cache_write_tokens": bad},
        "completion_tokens_details": {"reasoning_tokens": bad},
    }
    body = sse(
        {"choices": [{"delta": {"content": "Hi"}}]}, {"choices": [], "usage": usage}, "[DONE]"
    )
    u = _last_usage("groq", body.replace(b"Infinity", b"1e999"), "gsk_abcdefghijkl")
    assert (u.input_tokens, u.output_tokens) == (10, 4)
    assert (u.cached_tokens, u.cache_write_tokens, u.reasoning_tokens) == (0, 0, 0)


def test_openai_accepts_digit_strings_and_integral_floats():
    usage = {
        "prompt_tokens": 10,
        "completion_tokens": 4,
        "prompt_tokens_details": {"cached_tokens": "6", "cache_write_tokens": 2.0},
    }
    u = _last_usage("groq", sse({"choices": [], "usage": usage}, "[DONE]"), "gsk_abcdefghijkl")
    assert (u.cached_tokens, u.cache_write_tokens) == (6, 2)


@pytest.mark.parametrize("bad", ["1,920", "12.5", {"n": 1}, -5, True], ids=repr)
def test_anthropic_malformed_cache_fields_count_as_zero(bad):
    start = {
        "type": "message_start",
        "message": {
            "usage": {
                "input_tokens": 50,
                "cache_read_input_tokens": bad,
                "cache_creation_input_tokens": bad,
                "output_tokens": 1,
            }
        },
    }
    delta = {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hi"}}
    end = {"type": "message_delta", "usage": {"output_tokens": 7}}
    lines = [f"data: {json.dumps(o)}\n" for o in (start, delta, end, {"type": "message_stop"})]
    u = _last_usage("anthropic", "\n".join(lines).encode(), "sk-ant-abcdefghijkl")
    assert (u.input_tokens, u.cached_tokens, u.cache_write_tokens) == (50, 0, 0)


@pytest.mark.parametrize("bad", ["inf", "nan", "-Infinity", "1e999"])
def test_non_finite_cache_prices_are_ignored(bad):
    data = {
        "data": [
            {
                "id": "x/m",
                "pricing": {
                    "prompt": "0.000001",
                    "completion": "0.000002",
                    "input_cache_read": bad,
                    "input_cache_write": bad,
                },
            }
        ]
    }
    assert catalog._parse_openrouter(data)["x/m"] == [1.0, 2.0]
    price = catalog._price_from_list([1.0, 2.0, float(bad), float(bad)], "kunji catalog")
    assert (price.cache_read, price.cache_write) == (None, None)
    assert price.cost(1000, 0, cached_tokens=500) == pytest.approx(0.001)

import re
from datetime import UTC

import httpx
import pytest
from typer.testing import CliRunner

from kunji import __version__, keystore
from kunji.cli import app
from kunji.config import Config
from kunji.engine import fallback_chain, stream_turn
from kunji.providers import BUILTIN, Message, ProviderError

runner = CliRunner()


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_version_flag():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0 and __version__ in result.output


def test_welcome_when_nothing_configured():
    result = runner.invoke(app, [])
    assert result.exit_code == 0
    assert "kunji keys add" in result.output


def test_providers_list():
    result = runner.invoke(app, ["providers"])
    assert result.exit_code == 0
    for pid in ("openai", "anthropic", "gemini", "ollama"):
        assert pid in result.output


def test_keys_add_from_stdin_without_verify_then_list_and_remove():
    result = runner.invoke(
        app,
        ["keys", "add", "groq", "--key-stdin", "--no-verify", "--model", "llama-x"],
        input="gsk_abcdefghijklmnop\n",
    )
    assert result.exit_code == 0, result.output
    assert keystore.get_key("groq")[0] == "gsk_abcdefghijklmnop"
    cfg = Config.load()
    assert cfg.get("default_model") == "groq:llama-x"

    listed = runner.invoke(app, ["keys", "list"])
    assert "groq" in listed.output and "gsk_abcdefghijklmnop" not in listed.output

    removed = runner.invoke(app, ["keys", "remove", "groq", "--yes"])
    assert removed.exit_code == 0
    assert keystore.get_key("groq")[0] is None
    assert Config.load().get("default_model") == ""


def test_config_set_and_get():
    assert runner.invoke(app, ["config", "set", "display.currency", "INR"]).exit_code == 0
    assert "INR" in runner.invoke(app, ["config", "get", "display.currency"]).output
    assert runner.invoke(app, ["config", "set", "nope.x", "1"]).exit_code == 2


def test_budget_commands():
    assert runner.invoke(app, ["budget", "set", "openai", "2"]).exit_code == 0
    shown = runner.invoke(app, ["budget", "show"])
    assert "openai" in shown.output
    assert runner.invoke(app, ["budget", "clear", "openai"]).exit_code == 0


def test_custom_provider_validation():
    ok = runner.invoke(
        app, ["providers", "add", "lmstudio", "--base-url", "http://localhost:1234/v1", "--no-key"]
    )
    assert ok.exit_code == 0
    assert "lmstudio" in runner.invoke(app, ["providers"]).output
    bad = runner.invoke(app, ["providers", "add", "openai", "--base-url", "https://x"])
    assert bad.exit_code == 2


def test_stream_turn_records_usage_and_estimates():
    def handler(request):
        return httpx.Response(
            200, content=b'data: {"choices":[{"delta":{"content":"hey"}}]}\n\ndata: [DONE]\n\n'
        )

    cfg = Config.load()
    result = stream_turn(
        cfg,
        BUILTIN["ollama"],
        "llama",
        [Message("user", "hi")],
        transport=httpx.MockTransport(handler),
    )
    assert result.text == "hey" and result.usage.estimated
    from kunji import usage

    assert usage.summary(1)[0].requests == 1


def test_fallback_chain_skips_missing_keys():
    cfg = Config.load()
    cfg.set("fallback", ["groq:llama", "ollama:qwen"])
    chain = fallback_chain(cfg, BUILTIN["openai"], "gpt")
    assert [f"{s.id}:{m}" for s, m in chain] == ["openai:gpt", "ollama:qwen"]


def test_models_rejects_non_positive_limit():
    for limit in ("0", "-1"):
        result = runner.invoke(
            app,
            ["models", "openai", "--limit", limit],
        )

        assert result.exit_code == 2
        assert "greater than 0" in result.output


def test_usage_json_is_parseable_and_numeric():
    import json

    from kunji import usage

    usage.record("openai", "gpt-x", 100, 50, 0.25)
    usage.record("openai", "gpt-x", 10, 5, None)

    result = runner.invoke(app, ["usage", "--json", "-d", "30"])

    assert result.exit_code == 0
    assert result.stderr == ""
    data = json.loads(result.stdout)
    assert data["days"] == 30
    assert data["totals"] == {
        "requests": 2,
        "input_tokens": 110,
        "output_tokens": 55,
        "cost_usd": 0.25,
        "today_usd": 0.25,
        "unknown_cost_requests": 1,
    }
    assert data["models"] == [
        {
            "provider": "openai",
            "model": "gpt-x",
            "requests": 2,
            "input_tokens": 110,
            "output_tokens": 55,
            "cost_usd": 0.25,
            "unknown_cost_requests": 1,
        }
    ]


def test_usage_json_with_no_usage_is_empty():
    import json

    result = runner.invoke(app, ["usage", "--json"])

    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["days"] == 7
    assert data["models"] == []
    assert data["totals"]["cost_usd"] == 0
    assert data["totals"]["today_usd"] == 0


def test_usage_json_clamps_days_and_skips_non_finite_costs():
    import json

    from kunji import usage

    usage.record("openai", "gpt-x", 1, 1, float("inf"))

    result = runner.invoke(app, ["usage", "--json", "-d", "0"])

    assert result.exit_code == 0
    data = json.loads(result.stdout)
    assert data["days"] == 1
    assert data["models"][0]["cost_usd"] is None
    assert data["totals"]["cost_usd"] is None


def test_models_json_applies_search_limit_and_prices(monkeypatch):
    import json

    import kunji.cli as cli_module
    from kunji.config import Config

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "gpt-a"}, {"id": "gpt-b"}, {"id": "o1"}]})

    real = cli_module.make_provider
    monkeypatch.setattr(
        cli_module,
        "make_provider",
        lambda spec, **kw: real(
            spec, api_key="sk-test-123456789", transport=httpx.MockTransport(handler)
        ),
    )
    cfg = Config.load()
    cfg.set("pricing", {"openai:gpt-a": {"input": 1.5, "output": 6}})
    cfg.save()

    result = runner.invoke(app, ["models", "openai", "--json", "--search", "gpt"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == [
        {
            "id": "gpt-a",
            "input_usd_per_1m": 1.5,
            "output_usd_per_1m": 6.0,
            "price_source": "your config",
        },
        {"id": "gpt-b", "input_usd_per_1m": None, "output_usd_per_1m": None, "price_source": None},
    ]

    limited = runner.invoke(app, ["models", "openai", "--json", "--limit", "1"])
    assert [m["id"] for m in json.loads(limited.output)] == ["gpt-a"]


def test_models_json_nulls_non_finite_prices(monkeypatch):
    import json

    import kunji.cli as cli_module
    from kunji.config import Config

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"id": "gpt-a"}]})

    real = cli_module.make_provider
    monkeypatch.setattr(
        cli_module,
        "make_provider",
        lambda spec, **kw: real(
            spec, api_key="sk-test-123456789", transport=httpx.MockTransport(handler)
        ),
    )
    cfg = Config.load()
    cfg.set("pricing", {"openai:gpt-a": {"input": float("inf"), "output": 6}})
    cfg.save()

    result = runner.invoke(app, ["models", "openai", "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)[0]["input_usd_per_1m"] is None


def test_use_without_argument_shows_current_default():
    empty = runner.invoke(app, ["use"])
    assert empty.exit_code == 0
    assert "No default model yet" in _plain(empty.output)
    assert "kunji use provider:model" in _plain(empty.output)

    assert runner.invoke(app, ["use", "anthropic:claude-sonnet-4-5"]).exit_code == 0
    shown = runner.invoke(app, ["use"])
    assert shown.exit_code == 0
    assert "Default model: anthropic:claude-sonnet-4-5" in _plain(shown.output)
    assert "Change it: kunji use provider:model" in _plain(shown.output)
    assert Config.load().get("default_model") == "anthropic:claude-sonnet-4-5"


def test_use_without_argument_rejects_unusable_defaults():
    cfg = Config.load()
    cfg.set("default_model", "openai:\x1b]0;pwned\x07")
    cfg.save()
    escaped = runner.invoke(app, ["use"])
    assert escaped.exit_code == 0
    assert "]0;pwned" not in escaped.output
    assert "\x07" not in escaped.output
    assert "Saved default model is invalid" in _plain(escaped.output)

    cfg = Config.load()
    cfg.set("default_model", "nosuchprovider:some-model")
    cfg.save()
    removed = runner.invoke(app, ["use"])
    assert removed.exit_code == 0
    assert "Default model:" not in _plain(removed.output)
    assert "! " in _plain(removed.output)


@pytest.mark.parametrize("width", [40, 200])
def test_use_default_line_fits_terminal_width(console_at, width):
    cfg = Config.load()
    cfg.set("default_model", "anthropic:" + "m" * 120)
    cfg.save()
    console = console_at(width)

    result = runner.invoke(app, ["use"])

    assert result.exit_code == 0
    lines = console.export_text(styles=False, clear=False).splitlines()
    assert any("Default model:" in line for line in lines)
    assert all(len(line) <= width for line in lines), lines


# --- 429 Retry-After -------------------------------------------------------------


def _rate_limited_transport(first_headers, calls):
    ok = b'data: {"choices":[{"delta":{"content":"hey"}}]}\n\ndata: [DONE]\n\n'

    def handler(request):
        calls.append(1)
        if len(calls) == 1 or first_headers is None:
            return httpx.Response(429, headers=first_headers or {}, json={"error": "slow down"})
        return httpx.Response(200, content=ok)

    return httpx.MockTransport(handler)


def _run_429(monkeypatch, headers, max_wait=None, interrupt=False, always_429=False):
    import time as _time

    sleeps, ticks, calls = [], [], []
    if interrupt:

        def fake_sleep(s):
            raise KeyboardInterrupt

    else:
        fake_sleep = sleeps.append
    monkeypatch.setattr(_time, "sleep", fake_sleep)
    cfg = Config.load()
    if max_wait is not None:
        cfg.set("network.max_retry_wait", max_wait)
    transport = _rate_limited_transport(None if always_429 else headers, calls)
    if always_429:
        transport = httpx.MockTransport(
            lambda r: calls.append(1) or httpx.Response(429, headers=headers, json={"error": "x"})
        )
    try:
        result = stream_turn(
            cfg,
            BUILTIN["ollama"],
            "llama",
            [Message("user", "hi")],
            transport=transport,
            on_wait=ticks.append,
        )
    except ProviderError as exc:
        return exc, sleeps, ticks, calls
    return result, sleeps, ticks, calls


def test_429_retry_after_seconds_retries_same_model_once(monkeypatch):
    result, sleeps, ticks, calls = _run_429(monkeypatch, {"retry-after": "3"})
    assert result.text == "hey" and len(calls) == 2
    assert sleeps == [1.0, 1.0, 1.0] and ticks == [3, 2, 1, 0]


def test_429_retry_after_http_date(monkeypatch):
    from datetime import datetime, timedelta
    from email.utils import format_datetime

    when = datetime.now(UTC) + timedelta(seconds=5)
    result, sleeps, _, calls = _run_429(
        monkeypatch, {"retry-after": format_datetime(when, usegmt=True)}
    )
    assert result.text == "hey" and len(calls) == 2 and 3 <= len(sleeps) <= 5


def test_429_wait_longer_than_max_falls_back_immediately(monkeypatch):
    exc, sleeps, _, calls = _run_429(monkeypatch, {"retry-after": "30"})
    assert isinstance(exc, ProviderError) and exc.retry_after == 30
    assert sleeps == [] and len(calls) == 1


def test_429_max_retry_wait_zero_never_waits(monkeypatch):
    exc, sleeps, _, calls = _run_429(monkeypatch, {"retry-after": "1"}, max_wait=0)
    assert isinstance(exc, ProviderError) and sleeps == [] and len(calls) == 1


def test_429_second_429_after_retry_raises(monkeypatch):
    exc, sleeps, _, calls = _run_429(monkeypatch, {"retry-after": "1"}, always_429=True)
    assert isinstance(exc, ProviderError) and len(calls) == 2 and sleeps == [1.0]


def test_429_garbage_retry_after_ignored(monkeypatch):
    bad_values = ("soon", "-5", "nan", "inf", "99999999999", "", "1e1", "1_0", "+1", "1.5")
    for bad in bad_values:
        exc, sleeps, _, calls = _run_429(monkeypatch, {"retry-after": bad})
        assert isinstance(exc, ProviderError) and exc.retry_after is None
        assert sleeps == [] and len(calls) == 1


def test_429_ctrl_c_during_wait_skips_to_fallback(monkeypatch):
    exc, _, _, calls = _run_429(monkeypatch, {"retry-after": "4"}, interrupt=True)
    assert isinstance(exc, ProviderError) and exc.retryable and len(calls) == 1


def test_429_retry_after_zero_retries_immediately(monkeypatch):
    result, sleeps, ticks, calls = _run_429(monkeypatch, {"retry-after": "0"})
    assert result.text == "hey" and len(calls) == 2 and sleeps == [] and ticks == [0]


def test_429_retry_after_past_date_retries_immediately(monkeypatch):
    result, sleeps, _, calls = _run_429(
        monkeypatch, {"retry-after": "Wed, 21 Oct 2015 07:28:00 GMT"}
    )
    assert result.text == "hey" and len(calls) == 2 and sleeps == []


def test_429_retry_after_zero_with_max_wait_zero_does_not_retry(monkeypatch):
    exc, sleeps, _, calls = _run_429(monkeypatch, {"retry-after": "0"}, max_wait=0)
    assert isinstance(exc, ProviderError) and sleeps == [] and len(calls) == 1


def test_429_absurd_timezone_date_falls_back(monkeypatch):
    bad = "Wed, 21 Oct 2015 07:28:00 +9999999999"
    exc, sleeps, _, calls = _run_429(monkeypatch, {"retry-after": bad})
    assert isinstance(exc, ProviderError) and exc.retry_after is None
    assert sleeps == [] and len(calls) == 1


def test_429_without_on_wait_does_not_retry(monkeypatch):
    import time as _time

    monkeypatch.setattr(_time, "sleep", lambda s: pytest.fail("slept"))
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429, headers={"retry-after": "1"}, json={"error": "x"})

    transport = httpx.MockTransport(handler)
    with pytest.raises(ProviderError):
        stream_turn(
            Config.load(), BUILTIN["ollama"], "llama", [Message("user", "hi")], transport=transport
        )
    assert len(calls) == 1


def _usage_csv_rows(*args):
    import csv
    import io

    result = runner.invoke(app, ["usage", "--csv", *args])
    assert result.exit_code == 0
    assert "\x1b" not in result.stdout and "[" not in result.stdout.split("\r\n")[0]
    return result, list(csv.reader(io.StringIO(result.stdout, newline="")))


def test_usage_csv_header_known_unknown_and_estimated_rows():
    from datetime import datetime

    from kunji import usage

    usage.record("openai", "gpt-x", 100, 50, 0.25)
    usage.record("openai", "gpt-y", 10, 5, None, estimated=True)

    result, rows = _usage_csv_rows("-d", "30")

    raw = result.stdout_bytes
    assert raw.count(b"\r\n") == 3 and raw.count(b"\n") == 3
    assert rows[0] == [
        "time",
        "provider",
        "model",
        "input_tokens",
        "output_tokens",
        "cost_usd",
        "cost_USD",
        "estimated",
    ]
    known, unknown = rows[1], rows[2]
    assert datetime.fromisoformat(known[0]).utcoffset() is not None
    assert known[1:] == ["openai", "gpt-x", "100", "50", "0.25", "0.25", "false"]
    assert unknown[1:] == ["openai", "gpt-y", "10", "5", "", "", "true"]


def test_usage_csv_display_currency_column():
    from kunji import usage

    cfg = Config.load()
    cfg.set("display.currency", "INR")
    cfg.set("display.usd_rate", 80)
    cfg.save()
    usage.record("openai", "gpt-x", 1, 1, 0.5)

    _, rows = _usage_csv_rows()

    assert rows[0][5:7] == ["cost_usd", "cost_INR"]
    assert rows[1][5:7] == ["0.5", "40"]


def test_usage_csv_days_filter_and_clamp():
    import json
    import time

    from kunji import usage

    usage.record("openai", "new", 1, 1, 0.1)
    old = {"ts": time.time() - 10 * 86400, "provider": "openai", "model": "old", "in": 1, "out": 1}
    with usage.ledger_path().open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(old) + "\n")

    assert [r[2] for r in _usage_csv_rows("-d", "3")[1][1:]] == ["new"]
    assert [r[2] for r in _usage_csv_rows("-d", "30")[1][1:]] == ["old", "new"]
    assert [r[2] for r in _usage_csv_rows("-d", "0")[1][1:]] == ["new"]


def test_usage_csv_empty_has_header_only():
    _, rows = _usage_csv_rows()
    assert len(rows) == 1


@pytest.mark.parametrize(
    "prefix",
    ["=", "+", "-", "@", "\t", "\r", "\t=", " =", "\r=", " \t+", "\n-", "  @", "\x0c=", "\u00a0="],
)
@pytest.mark.parametrize("field", ["provider", "model"])
def test_usage_csv_blocks_formulas(field, prefix):
    from kunji import usage

    bad = prefix + "cmd()"
    provider, model = ("openai", bad) if field == "model" else (bad, "gpt-4o")
    usage.record(provider, model, 1, 1, 0.1)
    _, rows = _usage_csv_rows()
    assert rows[1][1:3] == [
        "'" + bad if field == "provider" else "openai",
        "'" + bad if field == "model" else "gpt-4o",
    ]


def test_usage_csv_leaves_normal_values_unchanged():
    from kunji import usage

    usage.record("open-ai@x", "gpt-4o=1+2", 1, 1, 0.1)
    _, rows = _usage_csv_rows()
    assert rows[1][1:3] == ["open-ai@x", "gpt-4o=1+2"]


def test_usage_csv_and_json_are_mutually_exclusive():
    result = runner.invoke(app, ["usage", "--csv", "--json"])
    assert result.exit_code == 2
    assert "not both" in result.output

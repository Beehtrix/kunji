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


def test_version_plain_is_one_line():
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output == f"kunji {__version__}\n"


@pytest.mark.parametrize("args", [["--version", "--verbose"], ["--verbose", "--version"]])
def test_version_verbose_any_order(args, monkeypatch):
    import platform

    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "release", lambda: "6.8.0")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(platform, "python_version", lambda: "3.12.4")
    result = runner.invoke(app, args)
    assert result.exit_code == 0
    assert result.output == f"kunji {__version__}\nPython 3.12.4 · Linux 6.8.0 (x86_64)\n"


def test_system_summary_windows_11(monkeypatch):
    import platform

    from kunji.cli import system_summary

    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(platform, "release", lambda: "10")
    monkeypatch.setattr(platform, "version", lambda: "10.0.22631")
    monkeypatch.setattr(platform, "win32_edition", lambda: "Professional")
    monkeypatch.setattr(platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(platform, "python_version", lambda: "3.12.4")
    assert system_summary() == "Python 3.12.4 · Windows 11 (AMD64)"


def test_system_summary_windows_server_is_not_11(monkeypatch):
    import platform

    from kunji.cli import system_summary

    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(platform, "release", lambda: "2025Server")
    monkeypatch.setattr(platform, "version", lambda: "10.0.26100")
    monkeypatch.setattr(platform, "win32_edition", lambda: "ServerStandard")
    monkeypatch.setattr(platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(platform, "python_version", lambda: "3.12.4")
    assert system_summary() == "Python 3.12.4 · Windows 2025Server (AMD64)"


def test_system_summary_windows_server_release_10(monkeypatch):
    import platform

    from kunji.cli import system_summary

    monkeypatch.setattr(platform, "system", lambda: "Windows")
    monkeypatch.setattr(platform, "release", lambda: "10")
    monkeypatch.setattr(platform, "version", lambda: "10.0.26100")
    monkeypatch.setattr(platform, "win32_edition", lambda: "ServerDatacenter")
    monkeypatch.setattr(platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(platform, "python_version", lambda: "3.12.4")
    assert system_summary() == "Python 3.12.4 · Windows Server (AMD64)"


def test_verbose_alone_is_harmless():
    result = runner.invoke(app, ["--verbose"])
    assert result.exit_code == 0
    assert "Python 3" not in result.output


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


def test_keys_list_json_masks_env_key(monkeypatch):
    import json

    raw = "gsk_abcdefghijklmnopqrstuvwx"
    monkeypatch.setenv("GROQ_API_KEY", raw)

    result = runner.invoke(app, ["keys", "list", "--json"])

    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    assert raw not in result.output
    assert raw[6:-4] not in result.output
    data = json.loads(result.stdout)
    assert data["providers"] == [
        {
            "id": "groq",
            "name": "Groq",
            "key_source": "env:GROQ_API_KEY",
            "default_model": None,
            "key": keystore.mask(raw),
        }
    ]


def test_keys_list_json_keychain_key_and_default_model():
    import json

    raw = "sk-keychainabcdefghijklmnop"
    keystore.set_key("openai", raw)
    cfg = Config.load()
    cfg.set("providers.openai", {"default_model": "gpt-x"})
    cfg.save()

    result = runner.invoke(app, ["keys", "list", "--json"])

    assert result.exit_code == 0, result.output
    assert raw not in result.output
    (entry,) = json.loads(result.stdout)["providers"]
    assert entry["id"] == "openai"
    assert entry["key_source"] == "keychain"
    assert entry["default_model"] == "gpt-x"
    assert entry["key"] == keystore.mask(raw)
    assert entry["key"].startswith("sk-key")
    assert "•" in entry["key"]


def test_keys_list_json_short_key_is_fully_masked(monkeypatch):
    import json

    monkeypatch.setenv("GROQ_API_KEY", "short-key")

    result = runner.invoke(app, ["keys", "list", "--json"])

    assert result.exit_code == 0
    assert "short-key" not in result.output
    assert json.loads(result.stdout)["providers"][0]["key"] == "•" * 8


def test_keys_list_json_all_includes_providers_without_keys():
    import json

    result = runner.invoke(app, ["keys", "list", "--all", "--json"])

    assert result.exit_code == 0
    by_id = {p["id"]: p for p in json.loads(result.stdout)["providers"]}
    assert {"openai", "groq", "ollama"} <= set(by_id)
    assert by_id["openai"]["key_source"] == "none"
    assert by_id["openai"]["key"] is None
    assert by_id["ollama"]["key_source"] == "none"
    assert by_id["ollama"]["key"] is None


def test_keys_list_json_with_no_providers_is_empty():
    import json

    result = runner.invoke(app, ["keys", "list", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"providers": []}


def test_providers_menu_list_shows_table_not_json(monkeypatch, capsys):
    from kunji import home as home_mod

    monkeypatch.setenv("GROQ_API_KEY", "gsk_abcdefghijklmnopqrstuvwx")
    monkeypatch.setattr(home_mod, "select", lambda *a, **k: "list")
    monkeypatch.setattr(home_mod.checkin, "check_updates_in_background", lambda cfg: None)

    home_mod.Home().do_providers()

    text = capsys.readouterr().out
    assert "Provider" in text
    assert "groq" in text
    assert "ENV" in text
    assert "gsk_abcdefghijklmnopqrstuvwx" not in text
    assert '"providers"' not in text


def test_config_set_and_get():
    assert runner.invoke(app, ["config", "set", "display.currency", "INR"]).exit_code == 0
    assert "INR" in runner.invoke(app, ["config", "get", "display.currency"]).output
    assert runner.invoke(app, ["config", "set", "nope.x", "1"]).exit_code == 2


def test_config_set_timeout_validates():
    ok = runner.invoke(app, ["config", "set", "network.timeout", "600"])
    assert ok.exit_code == 0
    assert Config.load().get("network.timeout") == 600
    for key in ("network.timeout", "network.connect_timeout"):
        for bad in ("-5", "0", "abc", "nan", "inf", "true"):
            result = runner.invoke(app, ["config", "set", "--", key, bad])
            assert result.exit_code == 2, (key, bad)
            assert key in result.output
    assert Config.load().get("network.timeout") == 600
    assert Config.load().get("network.connect_timeout") == 10


def _timeout_transport(exc=httpx.ReadTimeout):
    def handler(request):
        raise exc("timed out", request=request)

    return httpx.MockTransport(handler)


def test_compare_shows_timeout_hint(monkeypatch):
    from kunji import compare as compare_mod

    real = compare_mod.stream_turn

    def patched(*args, **kwargs):
        return real(*args, transport=_timeout_transport(), record=False, **kwargs)

    monkeypatch.setattr(compare_mod, "stream_turn", patched)
    result = runner.invoke(app, ["compare", "-m", "ollama:llama3", "hello"])
    out = " ".join(_plain(result.output).split())
    assert "kunji config set network.timeout" in out
    assert "Is Ollama running" not in out


def test_keys_test_shows_timeout_hint(monkeypatch):
    from kunji import cli
    from kunji.providers import make_provider as real

    def patched(spec, **kwargs):
        return real(spec, transport=_timeout_transport(), **kwargs)

    monkeypatch.setattr(cli, "make_provider", patched)
    result = runner.invoke(app, ["keys", "test", "ollama"])
    out = " ".join(_plain(result.output).split())
    assert result.exit_code == 1
    assert "kunji config set network.timeout" in out
    assert "Is Ollama running" not in out


def test_config_set_rejects_huge_timeouts():
    for bad in ("1" + "0" * 400, "1e12", "86401"):
        result = runner.invoke(app, ["config", "set", "network.timeout", bad])
        assert result.exit_code == 2, bad
        assert "network.timeout" in result.output
        assert "Traceback" not in result.output
    assert runner.invoke(app, ["config", "set", "network.timeout", "86400"]).exit_code == 0


def test_budget_commands():
    assert runner.invoke(app, ["budget", "set", "openai", "2"]).exit_code == 0
    shown = runner.invoke(app, ["budget", "show"])
    assert "openai" in shown.output
    assert runner.invoke(app, ["budget", "clear", "openai"]).exit_code == 0


def test_budget_show_json_reports_scope_limit_spent_and_state():
    import json

    from kunji import usage

    assert runner.invoke(app, ["config", "set", "display.currency", "INR"]).exit_code == 0
    assert runner.invoke(app, ["config", "set", "display.usd_rate", "2"]).exit_code == 0
    assert runner.invoke(app, ["budget", "set", "all", "200"]).exit_code == 0
    assert runner.invoke(app, ["budget", "set", "openai", "10"]).exit_code == 0
    assert runner.invoke(app, ["budget", "set", "groq", "1"]).exit_code == 0
    usage.record("openai", "gpt-x", 10, 5, 4.0)
    usage.record("groq", "llama-x", 10, 5, 0.75)

    result = runner.invoke(app, ["budget", "show", "--json"])

    assert result.exit_code == 0, result.output
    assert result.stderr == ""
    data = json.loads(result.stdout)
    assert data["currency"] == "INR"
    by_scope = {b["scope"]: b for b in data["budgets"]}
    assert by_scope["all"] == {"scope": "all", "limit": 200, "spent": 9.5, "state": "ok"}
    assert by_scope["openai"] == {"scope": "openai", "limit": 10, "spent": 8.0, "state": "warn"}
    assert by_scope["groq"] == {"scope": "groq", "limit": 1, "spent": 1.5, "state": "block"}


def test_budget_show_json_without_budgets_is_empty():
    import json

    result = runner.invoke(app, ["budget", "show", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.stdout) == {"currency": "USD", "budgets": []}


def test_budget_show_table_is_unchanged_without_json():
    assert runner.invoke(app, ["budget", "set", "openai", "2"]).exit_code == 0
    shown = runner.invoke(app, ["budget", "show"])
    assert shown.exit_code == 0
    assert "OK" in shown.output
    assert "{" not in shown.output


def test_usage_menu_budgets_shows_table_not_json(monkeypatch, capsys):
    from kunji import home as home_mod

    assert runner.invoke(app, ["budget", "set", "openai", "2"]).exit_code == 0
    monkeypatch.setattr(home_mod, "select", lambda *a, **k: "budgets")
    monkeypatch.setattr(home_mod.checkin, "check_updates_in_background", lambda cfg: None)

    home_mod.Home().do_usage()

    out = capsys.readouterr().out
    assert "Budgets" in out
    assert "openai" in out
    assert '"budgets"' not in out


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


def _offline_doctor(monkeypatch):
    from kunji import checkin

    monkeypatch.setattr(checkin, "check_updates", lambda cfg, force=False: None)


def test_doctor_json_shape(monkeypatch):
    import json

    _offline_doctor(monkeypatch)
    result = runner.invoke(app, ["doctor", "--json"])

    assert result.exit_code == 0
    checks = json.loads(result.stdout)
    assert [c["name"] for c in checks][:3] == ["python", "config", "keychain"]
    for c in checks:
        assert set(c) == {"name", "status", "detail", "hint"}
        assert c["status"] in {"ok", "warn", "fail"}


def test_doctor_json_includes_python_and_kunji_versions(monkeypatch):
    import json
    import platform

    _offline_doctor(monkeypatch)
    result = runner.invoke(app, ["doctor", "--json"])

    by_name = {c["name"]: c for c in json.loads(result.stdout)}
    assert by_name["python"]["detail"] == platform.python_version()
    assert by_name["version"]["detail"] == f"{__version__}, up to date or offline"


def test_doctor_json_update_check_includes_current_version(monkeypatch):
    import json

    from kunji import checkin

    monkeypatch.setattr(checkin, "check_updates", lambda cfg, force=False: "99.0.0")
    result = runner.invoke(app, ["doctor", "--json"])

    update = next(c for c in json.loads(result.stdout) if c["name"] == "update")
    assert update["detail"] == f"{__version__}, latest 99.0.0"


def test_doctor_json_never_contains_keys_or_private_paths(monkeypatch, tmp_path):
    fake_key = "sk-fake-doctor-secret-1234567890"
    monkeypatch.setenv("OPENAI_API_KEY", fake_key)
    home = tmp_path / "alice"
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: home))
    monkeypatch.setenv("KUNJI_HOME", str(home / ".kunji"))
    _offline_doctor(monkeypatch)

    result = runner.invoke(app, ["doctor", "--json"])

    assert result.exit_code == 0
    assert fake_key not in result.output
    assert str(home) not in result.output
    config = next(c for c in __import__("json").loads(result.stdout) if c["name"] == "config")
    assert config["detail"].startswith("~")
    assert "openai" in next(
        c["detail"] for c in __import__("json").loads(result.stdout) if c["name"] == "providers"
    )


def test_doctor_json_strips_ips_and_user_dirs():
    from kunji.cli import _private

    text = "failed 192.168.1.20 and fe80::1:2 in /home/bob/.config and C:\\Users\\Bob\\x"
    out = _private(text)
    assert "192.168.1.20" not in out
    assert "fe80" not in out
    assert "bob" not in out.lower()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("/srv/data/home/config/config.toml", "/srv/data/home/config/config.toml"),
        ("/projects/x/home/~/c", "/projects/x/home/~/c"),
        ("/home/alice/x", "~/x"),
        ("/Users/alice/x", "~/x"),
        ("C:\\Users\\Alice\\x", "~\\x"),
        ("d:/users/alice/x", "~/x"),
        ("error at /home/bob/app: denied", "error at ~/app: denied"),
        ("path='/home/bob/app'", "path='~/app'"),
        ("connect 10.0.0.5 failed", "connect <ip> failed"),
        ("peer fe80::1:2 down", "peer <ip> down"),
        ("3.11.15", "3.11.15"),
        ("0.1.4, up to date or offline", "0.1.4, up to date or offline"),
        ("0.1.4, latest 0.2.0", "0.1.4, latest 0.2.0"),
        ("1.2.3.4.5", "1.2.3.4.5"),
    ],
)
def test_private_scrubs_only_what_it_should(text, expected):
    from kunji.cli import _private

    assert _private(text) == expected


def test_doctor_json_exits_nonzero_when_a_check_fails(monkeypatch):
    import json

    _offline_doctor(monkeypatch)
    monkeypatch.setattr(keystore, "backend_available", lambda: False)

    result = runner.invoke(app, ["doctor", "--json"])

    assert result.exit_code == 1
    keychain = next(c for c in json.loads(result.stdout) if c["name"] == "keychain")
    assert keychain["status"] == "fail"
    assert keychain["hint"]


def test_doctor_keychain_probe_deleted_on_success(monkeypatch):
    import json

    _offline_doctor(monkeypatch)
    deleted = []
    monkeypatch.setattr(keystore, "backend_available", lambda: True)
    monkeypatch.setattr(keystore, "set_key", lambda name, value: None)
    monkeypatch.setattr(keystore, "get_key", lambda n, env=(): ("probe-value-123456", "x"))
    monkeypatch.setattr(keystore, "delete_key", lambda name: deleted.append(name) or True)

    result = runner.invoke(app, ["doctor", "--json"])

    keychain = next(c for c in json.loads(result.stdout) if c["name"] == "keychain")
    assert keychain["status"] == "ok"
    assert deleted == ["kunji-doctor"]


def test_doctor_keychain_readback_mismatch_fails_and_cleans_up(monkeypatch):
    import json

    _offline_doctor(monkeypatch)
    deleted = []
    monkeypatch.setattr(keystore, "backend_available", lambda: True)
    monkeypatch.setattr(keystore, "set_key", lambda name, value: None)
    monkeypatch.setattr(keystore, "get_key", lambda name, env=(): ("something-else", "keychain"))
    monkeypatch.setattr(keystore, "delete_key", lambda name: deleted.append(name) or True)

    result = runner.invoke(app, ["doctor", "--json"])

    keychain = next(c for c in json.loads(result.stdout) if c["name"] == "keychain")
    assert keychain["status"] == "fail"
    assert deleted == ["kunji-doctor"]


def test_doctor_live_ui_still_works(monkeypatch):
    _offline_doctor(monkeypatch)
    result = runner.invoke(app, ["doctor"])

    assert result.exit_code == 0
    assert "Python" in result.output
    assert "Config is writable" in result.output


def test_doctor_live_ui_shows_upgrade_hint_when_update_available(monkeypatch, console_at):
    from kunji import checkin

    console = console_at(100)
    monkeypatch.setattr(checkin, "check_updates", lambda cfg, force=False: "99.0.0")
    result = runner.invoke(app, ["doctor"])

    text = console.export_text(styles=False, clear=False)
    assert result.exit_code == 0
    assert "Update available: 99.0.0" in text
    assert "run: kunji upgrade" in text


def test_doctor_from_home_menu_shows_live_screen_not_json(monkeypatch, console_at):
    from kunji import home as home_mod

    _offline_doctor(monkeypatch)
    console = console_at(100)
    home_mod.Home().do_doctor()

    text = console.export_text(styles=False, clear=False)
    assert "Config is writable" in text
    assert not text.lstrip().startswith("[")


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


def test_config_context_limit_with_dotted_model_name(tmp_path, monkeypatch):
    from kunji.catalog import Catalog

    monkeypatch.setenv("KUNJI_HOME", str(tmp_path))
    key = "context_limits.openai:gpt-4.1"
    assert runner.invoke(app, ["config", "set", key, "100000"]).exit_code == 0
    cfg = Config.load()
    assert cfg.data["context_limits"] == {"openai:gpt-4.1": 100000}
    assert Catalog(cfg).context_for("openai", "gpt-4.1") == 100000
    assert "100000" in runner.invoke(app, ["config", "get", key]).output
    assert runner.invoke(app, ["config", "unset", key]).exit_code == 0
    cfg = Config.load()
    assert cfg.data["context_limits"] == {}
    assert Catalog(cfg).context_for("openai", "gpt-4.1") is None


def test_config_price_with_dotted_model_name(tmp_path, monkeypatch):
    from kunji.catalog import Catalog

    monkeypatch.setenv("KUNJI_HOME", str(tmp_path))
    for field, value in (("input", "2"), ("output", "8")):
        key = f"pricing.openai:gpt-4.1.{field}"
        assert runner.invoke(app, ["config", "set", key, value]).exit_code == 0
    cfg = Config.load()
    assert cfg.data["pricing"] == {"openai:gpt-4.1": {"input": 2, "output": 8}}
    assert Catalog(cfg).price_for("openai", "gpt-4.1").input == 2
    assert runner.invoke(app, ["config", "unset", "pricing.openai:gpt-4.1.input"]).exit_code == 0
    assert Config.load().data["pricing"] == {"openai:gpt-4.1": {"output": 8}}


def _compare_json_run(monkeypatch, extra=()):
    import json

    from kunji import compare as compare_mod

    calls = []
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-key-123456")

    def handler(request):
        body = json.loads(request.content)
        calls.append(body["model"])
        if body["model"] == "bad":
            return httpx.Response(401, json={"error": {"message": "bad key sk-secret-key-123456"}})
        return httpx.Response(
            200,
            content=(
                b'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n'
                b'data: {"choices":[],"usage":{"prompt_tokens":7,"completion_tokens":3}}\n\n'
                b"data: [DONE]\n\n"
            ),
        )

    real = compare_mod.stream_turn

    def patched(*args, **kwargs):
        return real(*args, transport=httpx.MockTransport(handler), record=False, **kwargs)

    monkeypatch.setattr(compare_mod, "stream_turn", patched)
    result = runner.invoke(
        app, ["compare", "hi", "there", "-m", "openai:good", "-m", "openai:bad", "--json", *extra]
    )
    return result, calls


def test_compare_json_two_models_one_fails(monkeypatch):
    import json

    result, calls = _compare_json_run(monkeypatch)
    assert result.exit_code == 0
    data = json.loads(result.output)  # the whole output is the JSON, nothing else
    assert sorted(calls) == ["bad", "good"]
    assert data["prompt"] == "hi there"
    good, bad = data["models"]
    assert [good["model"], bad["model"]] == ["openai:good", "openai:bad"]
    assert [good["requested"], bad["requested"]] == ["openai:good", "openai:bad"]
    assert good["ok"] is True and good["error"] is None
    assert good["answer"] == "Hello"
    assert (good["input_tokens"], good["output_tokens"]) == (7, 3)
    assert good["elapsed_seconds"] >= 0 and good["cost_usd"] is None  # no price known
    assert bad["ok"] is False and bad["answer"] is None
    assert bad["error"] and "sk-secret-key-123456" not in result.output
    assert bad["elapsed_seconds"] is None and bad["cost_usd"] is None


def test_compare_json_provider_only_ref_reports_resolved_model(monkeypatch):
    import json

    cfg = Config.load()
    cfg.set("providers.openai.default_model", "good")
    cfg.save()
    result, calls = _compare_json_run(monkeypatch, extra=("-m", "openai"))
    entries = json.loads(result.output)["models"]
    assert calls.count("good") == 2
    assert entries[2]["requested"] == "openai"
    assert entries[2]["model"] == "openai:good"


def test_compare_json_unknown_provider_is_an_error_entry(monkeypatch):
    import json

    result = runner.invoke(app, ["compare", "hi", "-m", "nope:x", "--json"])
    assert result.exit_code == 0
    entry = json.loads(result.output)["models"][0]
    assert entry["ok"] is False and entry["error"]


def test_keys_list_survives_naive_added_timestamp():
    from kunji.config import config_path

    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[providers.ollama]\nadded = "2025-01-01T10:00:00"\n', encoding="utf-8")
    result = runner.invoke(app, ["keys", "list"])
    assert result.exit_code == 0, result.output
    assert "ollama" in result.output

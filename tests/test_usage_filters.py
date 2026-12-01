import csv
import io
import json
import re
from datetime import date, datetime, timedelta

import pytest
from typer.testing import CliRunner

from kunji import usage
from kunji.cli import app
from kunji.providers import ProviderError

runner = CliRunner()


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _seed(provider: str, model: str, cost, days_ago: int = 0, tin: int = 100, tout: int = 50):
    day = date.today() - timedelta(days=days_ago)
    ts = datetime(day.year, day.month, day.day, 12, 0).timestamp()
    entry = {"ts": ts, "provider": provider, "model": model, "in": tin, "out": tout, "cost": cost}
    usage.ledger_path().parent.mkdir(parents=True, exist_ok=True)
    with usage.ledger_path().open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


@pytest.fixture
def ledger():
    _seed("openai", "gpt-4o-mini", 0.50)
    _seed("openai", "gpt-4o-mini", 0.25, tin=10, tout=5)
    _seed("openai", "gpt-4.1", 2.0)
    _seed("groq", "llama-3.3-70b", 0.125)
    _seed("groq", "gpt-4o-mini", 0.0625)
    _seed("openai", "gpt-4o-mini", 4.0, days_ago=20)


def _json(*args):
    result = runner.invoke(app, ["usage", "--json", *args])
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def _pairs(data):
    return sorted((m["provider"], m["model"]) for m in data["models"])


def test_provider_filter_keeps_only_that_provider_and_its_totals(ledger):
    data = _json("--provider", "groq")

    assert _pairs(data) == [("groq", "gpt-4o-mini"), ("groq", "llama-3.3-70b")]
    assert data["totals"]["requests"] == 2
    assert data["totals"]["input_tokens"] == 200
    assert data["totals"]["output_tokens"] == 100
    assert data["totals"]["cost_usd"] == pytest.approx(0.1875)
    assert data["totals"]["today_usd"] == pytest.approx(0.1875)


def test_model_filter_matches_across_providers(ledger):
    data = _json("--model", "gpt-4o-mini")

    assert _pairs(data) == [("groq", "gpt-4o-mini"), ("openai", "gpt-4o-mini")]
    assert data["totals"]["requests"] == 3
    assert data["totals"]["cost_usd"] == pytest.approx(0.8125)


def test_provider_and_model_filters_work_together(ledger):
    data = _json("--provider", "openai", "--model", "gpt-4o-mini")

    assert _pairs(data) == [("openai", "gpt-4o-mini")]
    assert data["totals"]["requests"] == 2
    assert data["totals"]["input_tokens"] == 110
    assert data["totals"]["cost_usd"] == pytest.approx(0.75)
    assert data["totals"]["today_usd"] == pytest.approx(0.75)


def test_filters_combine_with_days(ledger):
    week = _json("--provider", "openai", "--model", "gpt-4o-mini")
    month = _json("-d", "30", "--provider", "openai", "--model", "gpt-4o-mini")

    assert week["totals"]["requests"] == 2
    assert month["days"] == 30
    assert month["totals"]["requests"] == 3
    assert month["totals"]["cost_usd"] == pytest.approx(4.75)
    assert month["totals"]["today_usd"] == pytest.approx(0.75)


def test_filters_ignore_case_and_surrounding_spaces(ledger):
    data = _json("--provider", " GROQ ", "--model", "LLAMA-3.3-70B")

    assert _pairs(data) == [("groq", "llama-3.3-70b")]


def test_no_filters_still_shows_everything(ledger):
    data = _json()

    assert data["totals"]["requests"] == 5


def test_table_shows_only_matching_rows_and_filtered_totals(ledger):
    result = runner.invoke(app, ["usage", "--provider", "groq"])

    assert result.exit_code == 0, result.output
    out = _plain(result.output)
    assert "llama-3.3-70b" in out
    assert "gpt-4o-mini" in out
    assert "gpt-4.1" not in out
    assert "openai" not in out
    assert "provider groq" in out
    assert "$0.19" in out
    assert "$2.94" not in out


def test_table_model_filter_hides_other_models(ledger):
    result = runner.invoke(app, ["usage", "--model", "gpt-4.1"])

    out = _plain(result.output)
    assert result.exit_code == 0, result.output
    assert "gpt-4.1" in out
    assert "gpt-4o-mini" not in out
    assert "llama" not in out
    assert "model gpt-4.1" in out


def test_table_with_no_matching_rows_says_so(ledger):
    result = runner.invoke(app, ["usage", "--provider", "groq", "--model", "gpt-4.1"])

    assert result.exit_code == 0, result.output
    assert "No usage matches those filters." in _plain(result.output)


def test_unknown_provider_is_a_friendly_error(ledger):
    result = runner.invoke(app, ["usage", "--provider", "nope"])

    assert result.exit_code != 0
    assert isinstance(result.exception, ProviderError)
    assert "Unknown provider 'nope'." in str(result.exception)
    assert "groq" in result.exception.hint


def test_csv_is_filtered(ledger):
    result = runner.invoke(app, ["usage", "--csv", "-d", "30", "--provider", "groq"])

    assert result.exit_code == 0, result.output
    rows = list(csv.reader(io.StringIO(result.stdout, newline="")))
    assert [r[1] for r in rows[1:]] == ["groq", "groq"]
    assert sorted(r[2] for r in rows[1:]) == ["gpt-4o-mini", "llama-3.3-70b"]


def test_by_day_is_filtered(ledger):
    result = runner.invoke(app, ["usage", "--by", "day", "--model", "gpt-4.1"])

    assert result.exit_code == 0, result.output
    out = _plain(result.output)
    today = next(ln for ln in out.splitlines() if date.today().isoformat() in ln)
    assert " 1 " in today
    assert "$2.00" in today
    assert "model gpt-4.1" in out


def test_by_day_with_no_matching_usage_says_so(ledger):
    result = runner.invoke(
        app, ["usage", "--by", "day", "--provider", "groq", "--model", "gpt-4.1"]
    )

    assert result.exit_code == 0, result.output
    out = _plain(result.output)
    assert "No usage matches those filters." in out
    assert date.today().isoformat() not in out


def test_by_day_without_filters_still_lists_empty_days():
    result = runner.invoke(app, ["usage", "--by", "day"])

    assert result.exit_code == 0, result.output
    assert date.today().isoformat() in _plain(result.output)


def test_ledger_filter_helpers_keep_budget_spend_per_provider(ledger):
    assert usage.spent_today_usd("groq") == pytest.approx(0.1875)
    assert usage.spent_today_usd("openai", "gpt-4.1") == pytest.approx(2.0)
    assert usage.spent_today_usd() == pytest.approx(2.9375)

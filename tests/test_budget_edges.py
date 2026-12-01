"""Edge cases for daily budgets: thresholds, scopes, day boundaries and display currency."""

import json
import time
from datetime import date, datetime, timedelta

import pytest

from kunji import usage
from kunji.config import Config

TODAY = date(2024, 3, 15)


class _FrozenDate(date):
    @classmethod
    def today(cls):
        return TODAY


@pytest.fixture(autouse=True)
def frozen_today(monkeypatch):
    """Pin "today" so the local-midnight boundary never depends on the wall clock."""
    monkeypatch.setattr(usage, "date", _FrozenDate)
    usage.ledger_path().parent.mkdir(parents=True, exist_ok=True)


needs_tzset = pytest.mark.skipif(not hasattr(time, "tzset"), reason="time.tzset unavailable")


@pytest.fixture
def new_york_tz(monkeypatch):
    """Run under a non-UTC zone so a UTC-midnight regression would be caught."""
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _ts(day: date, hour=12, minute=0, second=0) -> float:
    return datetime(day.year, day.month, day.day, hour, minute, second).timestamp()


def _write(cost, provider="openai", ts=None):
    entry = {
        "ts": _ts(TODAY) if ts is None else ts,
        "provider": provider,
        "model": "m",
        "in": 1,
        "out": 1,
        "cost": cost,
    }
    with usage.ledger_path().open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def _cfg(budget: dict, currency="USD", rate=1.0) -> Config:
    cfg = Config.load()
    cfg.set("budget.daily", budget)
    cfg.set("display.currency", currency)
    cfg.set("display.usd_rate", rate)
    return cfg


def test_just_under_warn_threshold_is_ok():
    _write(7.99)
    status = usage.check_budget(_cfg({"openai": 10}), "openai")
    assert status.state == "ok"


def test_exactly_80_percent_warns():
    _write(8.0)
    status = usage.check_budget(_cfg({"openai": 10}), "openai")
    assert status.state == "warn"
    assert status.scope == "openai"
    assert status.spent == pytest.approx(8.0)
    assert status.limit == 10


def test_just_under_100_percent_warns_not_blocks():
    _write(9.99)
    assert usage.check_budget(_cfg({"openai": 10}), "openai").state == "warn"


def test_exactly_100_percent_blocks():
    _write(10.0)
    status = usage.check_budget(_cfg({"openai": 10}), "openai")
    assert status.state == "block"
    assert status.spent == pytest.approx(10.0)


def test_over_100_percent_blocks():
    _write(12.5)
    assert usage.check_budget(_cfg({"openai": 10}), "openai").state == "block"


def test_no_budget_set_is_none_even_with_spend():
    _write(50.0)
    status = usage.check_budget(_cfg({}), "openai")
    assert status.state == "none"
    assert status.scope == ""


def test_budget_for_another_provider_does_not_apply():
    _write(50.0)
    assert usage.check_budget(_cfg({"anthropic": 1}), "openai").state == "none"


def test_zero_or_negative_budget_is_ignored():
    _write(5.0)
    assert usage.check_budget(_cfg({"openai": 0, "all": -3}), "openai").state == "none"


def test_zero_spend_with_budget_is_ok():
    status = usage.check_budget(_cfg({"openai": 10}), "openai")
    assert status.state == "ok"
    assert status.spent == 0


def test_provider_budget_ignores_other_providers_spend():
    _write(9.0, provider="anthropic")
    assert usage.check_budget(_cfg({"openai": 10}), "openai").state == "ok"


def test_all_budget_counts_every_provider():
    _write(6.0, provider="openai")
    _write(4.0, provider="anthropic")
    status = usage.check_budget(_cfg({"all": 10}), "openai")
    assert status.state == "block"
    assert status.scope == "all"
    assert status.spent == pytest.approx(10.0)


def test_stricter_provider_budget_wins_over_looser_all_budget():
    _write(9.0, provider="openai")
    status = usage.check_budget(_cfg({"openai": 10, "all": 100}), "openai")
    assert status.state == "warn"
    assert status.scope == "openai"


def test_stricter_all_budget_wins_over_looser_provider_budget():
    _write(5.0, provider="openai")
    _write(5.0, provider="anthropic")
    status = usage.check_budget(_cfg({"openai": 100, "all": 10}), "openai")
    assert status.state == "block"
    assert status.scope == "all"


def test_tied_provider_and_all_budgets_report_provider_scope_when_warning():
    _write(8.5, provider="openai")
    status = usage.check_budget(_cfg({"openai": 10, "all": 10}), "openai")
    assert status.state == "warn"
    assert status.scope == "openai"


def test_tied_provider_and_all_budgets_report_provider_scope_when_blocking():
    _write(10.0, provider="openai")
    status = usage.check_budget(_cfg({"openai": 10, "all": 10}), "openai")
    assert status.state == "block"
    assert status.scope == "openai"


def test_block_beats_warn_across_scopes():
    _write(8.5, provider="openai")
    status = usage.check_budget(_cfg({"openai": 10, "all": 8.5}), "openai")
    assert status.state == "block"
    assert status.scope == "all"


@needs_tzset
@pytest.mark.usefixtures("new_york_tz")
def test_yesterdays_spend_does_not_count_today():
    yesterday = TODAY - timedelta(days=1)
    _write(100.0, ts=_ts(yesterday, 12))
    _write(100.0, ts=_ts(yesterday, 23, 59, 59))
    cfg = _cfg({"openai": 10, "all": 10})
    assert usage.spent_today_usd() == 0
    assert usage.check_budget(cfg, "openai").state == "ok"


@needs_tzset
@pytest.mark.usefixtures("new_york_tz")
def test_local_midnight_starts_the_new_day():
    yesterday = TODAY - timedelta(days=1)
    _write(9.0, ts=_ts(yesterday, 23, 59, 59))
    _write(8.0, ts=_ts(TODAY, 0, 0, 0))
    status = usage.check_budget(_cfg({"openai": 10}), "openai")
    assert status.state == "warn"
    assert status.spent == pytest.approx(8.0)


def test_only_todays_spend_counts_when_both_days_have_entries():
    _write(100.0, ts=_ts(TODAY - timedelta(days=1)))
    _write(3.0)
    status = usage.check_budget(_cfg({"openai": 10}), "openai")
    assert status.state == "ok"
    assert status.spent == pytest.approx(3.0)


def test_unknown_cost_entries_count_as_zero():
    _write(None)
    _write(8.0)
    assert usage.check_budget(_cfg({"openai": 10}), "openai").state == "warn"


def test_budget_is_in_display_currency_block_at_exact_limit():
    # 10 USD at 80 INR/USD is 800 INR, which equals the 800 INR budget.
    _write(10.0)
    status = usage.check_budget(_cfg({"openai": 800}, "INR", 80.0), "openai")
    assert status.state == "block"
    assert status.spent == pytest.approx(800.0)
    assert status.limit == 800


def test_budget_is_in_display_currency_warn_at_exact_80_percent():
    # 8 USD at 80 INR/USD is 640 INR, exactly 80% of 800 INR.
    _write(8.0)
    status = usage.check_budget(_cfg({"openai": 800}, "INR", 80.0), "openai")
    assert status.state == "warn"
    assert status.spent == pytest.approx(640.0)


def test_budget_number_is_not_treated_as_usd_when_currency_differs():
    # A budget of 10 INR is exceeded by 1 USD at 80 INR/USD, but 1 USD is far under 10 USD.
    _write(1.0)
    assert usage.check_budget(_cfg({"openai": 10}, "INR", 80.0), "openai").state == "block"
    assert usage.check_budget(_cfg({"openai": 10}, "USD", 1.0), "openai").state == "ok"


def test_all_budget_in_display_currency():
    _write(5.0, provider="openai")
    _write(5.0, provider="anthropic")
    status = usage.check_budget(_cfg({"all": 800}, "INR", 80.0), "anthropic")
    assert status.state == "block"
    assert status.scope == "all"

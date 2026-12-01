import json
import re
import time
from datetime import date, datetime, timedelta

import pytest
from typer.testing import CliRunner

from kunji import usage
from kunji.cli import _usage_bar, app

runner = CliRunner()


def _plain(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def _seed(day: date, hour: int, minute: int, cost, model="gpt-x", tin=10, tout=5):
    ts = datetime(day.year, day.month, day.day, hour, minute).timestamp()
    entry = {"ts": ts, "provider": "openai", "model": model, "in": tin, "out": tout, "cost": cost}
    with usage.ledger_path().open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def _seed_week():
    today = date.today()
    _seed(today - timedelta(days=4), 12, 0, 0.10)
    _seed(today - timedelta(days=4), 13, 0, 0.30)
    _seed(today - timedelta(days=2), 9, 0, 0.20)
    _seed(today, 10, 0, None)


def test_daily_groups_by_local_day_and_includes_zero_days():
    usage.ledger_path().parent.mkdir(parents=True, exist_ok=True)
    _seed_week()
    rows = usage.daily(7)
    today = date.today()
    assert [r.day for r in rows] == [today - timedelta(days=6 - i) for i in range(7)]
    by_offset = {(today - r.day).days: r for r in rows}
    assert by_offset[4].requests == 2 and by_offset[4].cost_usd == pytest.approx(0.40)
    assert by_offset[4].input_tokens == 20 and by_offset[4].output_tokens == 10
    assert by_offset[2].requests == 1
    assert by_offset[0].requests == 1 and by_offset[0].unknown_cost == 1
    for off in (6, 5, 3, 1):
        assert by_offset[off].requests == 0 and by_offset[off].cost_usd == 0


def test_daily_ignores_entries_outside_window_and_clamps_days():
    usage.ledger_path().parent.mkdir(parents=True, exist_ok=True)
    _seed(date.today() - timedelta(days=10), 12, 0, 1.0)
    _seed(date.today(), 12, 0, 0.5)
    assert sum(r.requests for r in usage.daily(3)) == 1
    assert len(usage.daily(3)) == 3
    assert len(usage.daily(0)) == 1


def test_daily_uses_local_date_not_utc(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("tzset not available")
    monkeypatch.setenv("TZ", "Pacific/Auckland")
    time.tzset()
    try:
        usage.ledger_path().parent.mkdir(parents=True, exist_ok=True)
        _seed(date.today(), 0, 30, 0.5)  # local 00:30 is the previous day in UTC
        rows = usage.daily(2)
        assert [r.requests for r in rows] == [0, 1]
    finally:
        monkeypatch.undo()
        time.tzset()


def test_bar_scales_to_peak_with_minimum_one_block():
    assert _usage_bar(0, 5) == ""
    assert _usage_bar(1, 0) == ""
    assert _usage_bar(5, 5) == "▇" * 20
    assert _usage_bar(2.5, 5) == "▇" * 10
    assert _usage_bar(0.001, 5) == "▇"


def _render(width, console_at, *args):
    console = console_at(width)
    result = runner.invoke(app, ["usage", "--by", "day", *args])
    assert result.exit_code == 0, result.output
    return _plain(console.export_text())


def test_by_day_wide_shows_bar_and_every_day(console_at):
    usage.ledger_path().parent.mkdir(parents=True, exist_ok=True)
    _seed_week()
    out = _render(120, console_at)
    for off in range(7):
        assert (date.today() - timedelta(days=off)).isoformat() in out
    for header in ("Date", "Requests", "Tokens", "Cost", "Trend"):
        assert header in out
    assert "▇" * 20 in out  # busiest day (0.40) fills the bar
    assert "▇" * 10 in out  # 0.20 is half
    assert "+?" in out  # today has an unpriced request
    today_line = next(ln for ln in out.splitlines() if date.today().isoformat() in ln)
    assert "▇" in today_line  # unpriced day still gets one block
    blank = (date.today() - timedelta(days=1)).isoformat()
    assert "▇" not in next(ln for ln in out.splitlines() if blank in ln)  # no requests, no bar


def test_daily_treats_non_finite_costs_as_unknown(console_at):
    usage.ledger_path().parent.mkdir(parents=True, exist_ok=True)
    today = date.today()
    _seed(today, 9, 0, float("inf"))
    _seed(today, 10, 0, float("nan"))
    _seed(today, 11, 0, 0.5)
    row = usage.daily(1)[0]
    assert row.requests == 3 and row.unknown_cost == 2
    assert row.cost_usd == pytest.approx(0.5)
    out = _render(120, console_at)
    assert "+?" in out


def test_by_day_narrow_drops_bar_but_keeps_date_and_cost(console_at):
    usage.ledger_path().parent.mkdir(parents=True, exist_ok=True)
    _seed_week()
    out = _render(40, console_at)
    assert "▇" not in out and "Trend" not in out
    assert "Date" in out and "Cost" in out
    assert date.today().isoformat() in out
    assert max(len(line) for line in out.splitlines()) <= 40


def test_by_day_empty_ledger(console_at):
    out = _render(80, console_at)
    assert "No usage yet" in out or date.today().isoformat() in out


def test_by_day_respects_days_option(console_at):
    out = _render(120, console_at, "-d", "2")
    assert (date.today() - timedelta(days=1)).isoformat() in out
    assert (date.today() - timedelta(days=2)).isoformat() not in out


@pytest.mark.parametrize("flag", ["--json", "--csv"])
def test_by_day_rejects_json_and_csv(flag):
    result = runner.invoke(app, ["usage", "--by", "day", flag])
    assert result.exit_code == 2
    assert "--by day" in result.output + result.stderr


def test_by_rejects_unknown_value():
    result = runner.invoke(app, ["usage", "--by", "week"])
    assert result.exit_code == 2
    assert "--by model or --by day" in result.output + result.stderr


def test_by_model_is_default_and_json_unchanged():
    usage.record("openai", "gpt-x", 1, 1, 0.1)
    result = runner.invoke(app, ["usage", "--by", "model", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["totals"]["requests"] == 1


def test_csv_and_json_together_still_rejected():
    result = runner.invoke(app, ["usage", "--csv", "--json"])
    assert result.exit_code == 2


def test_home_menu_passes_by_model_and_shows_model_table(monkeypatch, capsys):
    from kunji import home as home_mod

    usage.record("openai", "gpt-4o", 100, 50, 0.25)
    seen = []
    from kunji import cli

    real = cli.usage_cmd

    def spy(*a, **k):
        seen.append(k.get("by"))
        return real(*a, **k)

    monkeypatch.setattr("kunji.cli.usage_cmd", spy)
    monkeypatch.setattr(home_mod, "select", lambda *a, **k: "week")
    monkeypatch.setattr(home_mod.checkin, "check_updates_in_background", lambda cfg: None)
    home_mod.Home().do_usage()
    out = capsys.readouterr().out
    assert seen == ["model"]
    assert "gpt-4o" in out and "Model" in out and "Trend" not in out

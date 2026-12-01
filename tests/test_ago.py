"""Unit tests for kunji.cli.ago() relative-time formatting."""

from datetime import datetime, timedelta, timezone

import pytest

from kunji import cli

NOW = datetime(2025, 6, 15, 12, 0, 0, tzinfo=timezone.utc)  # noqa: UP017


@pytest.fixture(autouse=True)
def frozen_now(monkeypatch):
    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW if tz is None else NOW.astimezone(tz)

    monkeypatch.setattr(cli, "datetime", FrozenDatetime)


def _ago(**delta):
    return cli.ago((NOW - timedelta(**delta)).isoformat())


@pytest.mark.parametrize("value", [None, "", "not a date", "2025-13-45", "yesterday"])
def test_missing_or_invalid_returns_dash(value):
    assert cli.ago(value) == "—"


@pytest.mark.parametrize(
    ("delta", "expected"),
    [
        ({"seconds": 0}, "just now"),
        ({"seconds": 59}, "just now"),
        ({"seconds": 60}, "1 min ago"),
        ({"seconds": 119}, "1 min ago"),
        ({"seconds": 120}, "2 min ago"),
        ({"minutes": 59, "seconds": 59}, "59 min ago"),
        ({"minutes": 60}, "1 h ago"),
        ({"hours": 2}, "2 h ago"),
        ({"hours": 23, "minutes": 59, "seconds": 59}, "23 h ago"),
        ({"hours": 24}, "1 day ago"),
        ({"hours": 47, "minutes": 59}, "1 day ago"),
        ({"hours": 48}, "2 days ago"),
        ({"days": 6, "hours": 23, "minutes": 59, "seconds": 59}, "6 days ago"),
        ({"days": 7}, "1 week ago"),
        ({"days": 13, "hours": 23}, "1 week ago"),
        ({"days": 14}, "2 weeks ago"),
        ({"days": 365}, "52 weeks ago"),
    ],
)
def test_unit_boundaries(delta, expected):
    assert _ago(**delta) == expected


def test_timezone_offset_is_respected():
    # 12:00 UTC == 14:00 at +02:00, so 13:00+02:00 is one hour before NOW.
    tz = timezone(timedelta(hours=2))
    assert cli.ago(datetime(2025, 6, 15, 13, 0, tzinfo=tz).isoformat()) == "1 h ago"


def test_iso_string_with_utc_offset_parses():
    assert cli.ago("2025-06-15T11:59:00+00:00") == "1 min ago"


def test_future_timestamp_is_just_now():
    assert _ago(seconds=-3600) == "just now"


@pytest.mark.xfail(
    strict=True,
    raises=TypeError,
    reason="ago() raises TypeError for naive timestamps; only ValueError is caught",
)
def test_naive_timestamp_returns_dash():
    assert cli.ago("2025-06-15T11:00:00") == "—"

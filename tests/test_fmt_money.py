from __future__ import annotations

import pytest

from kunji.catalog import fmt_money, to_display
from kunji.config import Config


def make_cfg(tmp_path, **display) -> Config:
    return Config(data={"display": display} if display else {}, path=tmp_path / "config.toml")


@pytest.mark.parametrize(
    ("usd", "expected"),
    [
        (0, "$0"),
        (0.0, "$0"),
        (1.5, "$1.50"),
        (1, "$1.00"),
        (0.01, "$0.01"),
        (0.0099, "$0.0099"),
        (0.0012, "$0.0012"),
        (0.0001, "$0.0001"),
        (0.00009, "<$0.0001"),
        (0.000001, "<$0.0001"),
        (1234.56, "$1,234.56"),
        (1234567.891, "$1,234,567.89"),
    ],
)
def test_usd_amounts(tmp_path, usd, expected):
    assert fmt_money(make_cfg(tmp_path), usd) == expected


def test_none_is_dash(tmp_path):
    assert fmt_money(make_cfg(tmp_path), None) == "—"


def test_none_with_display_amount_is_not_dash(tmp_path):
    assert fmt_money(make_cfg(tmp_path), None, display_amount=2.0) == "$2.00"


def test_unset_display_config_defaults_to_usd(tmp_path):
    assert fmt_money(make_cfg(tmp_path), 2.5) == "$2.50"


@pytest.mark.parametrize(
    ("currency", "symbol"),
    [("INR", "₹"), ("EUR", "€"), ("GBP", "£"), ("JPY", "¥"), ("USD", "$")],
)
def test_known_currency_symbols(tmp_path, currency, symbol):
    cfg = make_cfg(tmp_path, currency=currency)
    assert fmt_money(cfg, 2.0) == f"{symbol}2.00"


def test_currency_code_is_case_insensitive(tmp_path):
    assert fmt_money(make_cfg(tmp_path, currency="inr"), 2.0) == "₹2.00"


def test_currency_without_symbol_uses_code_prefix(tmp_path):
    cfg = make_cfg(tmp_path, currency="BRL")
    assert fmt_money(cfg, 2.0) == "BRL 2.00"
    assert fmt_money(cfg, 0) == "BRL 0"
    assert fmt_money(cfg, 0.00001) == "<BRL 0.0001"
    assert fmt_money(cfg, 0.0012) == "BRL 0.0012"


@pytest.mark.parametrize(
    ("usd", "expected"),
    [
        (1, "₹84.00"),
        (0, "₹0"),
        (100, "₹8,400.00"),
        (0.0001, "₹0.0084"),
        (0.000001, "<₹0.0001"),
    ],
)
def test_inr_applies_usd_rate(tmp_path, usd, expected):
    cfg = make_cfg(tmp_path, currency="INR", usd_rate=84.0)
    assert fmt_money(cfg, usd) == expected


def test_usd_rate_scales_symbol_less_currency(tmp_path):
    cfg = make_cfg(tmp_path, currency="BRL", usd_rate=5.0)
    assert fmt_money(cfg, 2.0) == "BRL 10.00"


@pytest.mark.parametrize("rate", [0, -3, "abc", None])
def test_invalid_usd_rate_falls_back_to_one(tmp_path, rate):
    cfg = make_cfg(tmp_path, currency="INR", usd_rate=rate)
    assert to_display(cfg, 2.0) == 2.0
    assert fmt_money(cfg, 2.0) == "₹2.00"


def test_numeric_string_usd_rate_is_accepted(tmp_path):
    cfg = make_cfg(tmp_path, currency="INR", usd_rate="84")
    assert fmt_money(cfg, 1) == "₹84.00"


def test_display_amount_is_not_converted(tmp_path):
    cfg = make_cfg(tmp_path, currency="INR", usd_rate=84.0)
    assert fmt_money(cfg, 1.0, display_amount=5.0) == "₹5.00"
    assert fmt_money(cfg, 1.0) == "₹84.00"


def test_display_amount_overrides_usd_amount(tmp_path):
    cfg = make_cfg(tmp_path)
    assert fmt_money(cfg, 9.0, display_amount=0.5) == "$0.50"


@pytest.mark.parametrize(
    ("display_amount", "expected"),
    [(0, "$0"), (0.00005, "<$0.0001"), (0.005, "$0.0050"), (1234.5, "$1,234.50")],
)
def test_display_amount_formatting(tmp_path, display_amount, expected):
    assert fmt_money(make_cfg(tmp_path), None, display_amount=display_amount) == expected

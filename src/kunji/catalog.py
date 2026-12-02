"""Model prices for the live cost meter.

Price lookup order (first match wins):
  1. Your own overrides in config:  [pricing."provider:model"] input = 0.15, output = 0.6
  2. Kunji's curated catalog (catalog/pricing.json in the repo, fetched + cached 24h)
  3. OpenRouter's public model list (fetched + cached 24h)

Context window sizes (tokens) come from the same OpenRouter list and are cached next to the
prices. Your own `[context_limits] "provider:model" = 200000` in config wins over them.

All prices are USD per 1 million tokens. Fetching sends no user data.

Cached input has its own optional prices (`cache_read`, `cache_write`). When a model has none,
cached and cache-write tokens are priced at the normal input rate, so cost is never
under-estimated.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from kunji import __version__
from kunji.config import Config, atomic_write, cache_dir
from kunji.constants import CACHE_TTL_SECONDS, CATALOG_URL, MAX_TOKENS, OPENROUTER_MODELS_URL
from kunji.network import client_options


@dataclass(frozen=True)
class Price:
    input: float  # USD per 1M input tokens
    output: float  # USD per 1M output tokens
    source: str
    cache_read: float | None = None  # USD per 1M cached input tokens, if known
    cache_write: float | None = None  # USD per 1M cache-write input tokens, if known

    def cost(
        self,
        input_tokens: int,
        output_tokens: int,
        cached_tokens: int = 0,
        cache_write_tokens: int = 0,
    ) -> float:
        """`input_tokens` is the total input; cached and cache-write tokens are subsets of it."""
        cached = max(0, min(cached_tokens, input_tokens))
        written = max(0, min(cache_write_tokens, input_tokens - cached))
        plain = input_tokens - cached - written
        cache_read = self.input if self.cache_read is None else self.cache_read
        cache_write = self.input if self.cache_write is None else self.cache_write
        total = (
            plain * self.input
            + cached * cache_read
            + written * cache_write
            + output_tokens * self.output
        )
        return total / 1_000_000


_DATE_SUFFIX = re.compile(r"(-\d{8}|-\d{4}-\d{2}-\d{2}|-latest|-preview)$")


def normalize(model_id: str) -> str:
    value = model_id.lower().strip()
    value = re.sub(r"[._:\s]+", "-", value)
    prev = None
    while prev != value:
        prev = value
        value = _DATE_SUFFIX.sub("", value)
    return value


def _cache_file(name: str) -> Path:
    return cache_dir() / name


def _read_cache(name: str) -> dict[str, Any] | None:
    path = _cache_file(name)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _fresh(blob: dict[str, Any] | None) -> bool:
    return bool(blob) and time.time() - float(blob.get("fetched_at", 0)) < CACHE_TTL_SECONDS


def _fetch_json(url: str, timeout: float = 6.0, proxy: str | None = None) -> Any:
    with httpx.Client(
        timeout=timeout,
        headers={"user-agent": f"kunji/{__version__}"},
        **client_options(proxy),
    ) as client:
        response = client.get(url)
        response.raise_for_status()
        return response.json()


def _optional_price(pricing: dict, key: str) -> float | None:
    """A per-token price from OpenRouter, in USD per 1M tokens. None if absent or invalid."""
    try:
        value = float(pricing[key]) * 1_000_000
    except (KeyError, TypeError, ValueError):
        return None
    return round(value, 6) if math.isfinite(value) and value >= 0 else None


def _parse_openrouter(data: Any) -> dict[str, list[float | None]]:
    out: dict[str, list[float | None]] = {}
    for item in (data or {}).get("data", []):
        try:
            pricing = item.get("pricing") or {}
            prompt = float(pricing.get("prompt", 0)) * 1_000_000
            completion = float(pricing.get("completion", 0)) * 1_000_000
        except (TypeError, ValueError):
            continue
        if prompt < 0 or completion < 0:
            continue
        entry: list[float | None] = [round(prompt, 6), round(completion, 6)]
        cache_read = _optional_price(pricing, "input_cache_read")
        cache_write = _optional_price(pricing, "input_cache_write")
        if cache_read is not None or cache_write is not None:
            entry += [cache_read, cache_write]
        out[str(item.get("id"))] = entry
    return out


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):  # exact: never goes through float, which overflows
        return value if 1 <= value <= MAX_TOKENS else None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number) or not number.is_integer():  # 1.5 is not a size
        return None
    return int(number) if 1 <= number <= MAX_TOKENS else None


def _parse_openrouter_context(data: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in (data or {}).get("data", []):
        if not isinstance(item, dict):
            continue
        length = _positive_int(item.get("context_length"))
        if length is not None:
            out[str(item.get("id"))] = length
    return out


def _parse_openrouter_text_only(data: Any) -> list[str]:
    """Ids of models OpenRouter lists as not accepting images (input modalities without 'image').

    Models that do not say what they accept are left out, so they count as unknown.
    """
    out: list[str] = []
    for item in (data or {}).get("data", []):
        if not isinstance(item, dict):
            continue
        arch = item.get("architecture")
        modalities = arch.get("input_modalities") if isinstance(arch, dict) else None
        if isinstance(modalities, list) and modalities and "image" not in modalities:
            out.append(str(item.get("id")))
    return out


def _openrouter_blob(data: Any) -> dict[str, Any]:
    return {
        "prices": _parse_openrouter(data),
        "context": _parse_openrouter_context(data),
        "text_only": _parse_openrouter_text_only(data),
    }


def refresh(cfg: Config, force: bool = False) -> None:
    """Refresh cached catalogs. Never raises — prices are a nice-to-have."""
    if not cfg.get("network.catalog", True):
        return
    for name, url, parser in (
        ("openrouter_prices.json", OPENROUTER_MODELS_URL, _openrouter_blob),
        ("kunji_prices.json", CATALOG_URL, lambda d: {"prices": (d or {}).get("models", {})}),
    ):
        cached = _read_cache(name)
        migrating = False
        if not force and _fresh(cached):
            # A cache written before context sizes were stored is refetched once per cache
            # period, so a failing fetch does not repeat on every start.
            migrating = name == "openrouter_prices.json" and "context" not in cached
            if not migrating or _recent(cached.get("context_attempt_at")):
                continue
        try:
            fields = parser(_fetch_json(url, proxy=cfg.proxy))
        except Exception:  # noqa: BLE001 - offline or blocked is fine
            if migrating:
                _write_cache(name, {**cached, "context_attempt_at": time.time()})
            continue
        _write_cache(name, {"fetched_at": time.time(), **fields})


def _recent(stamp: Any) -> bool:
    try:
        return 0 <= time.time() - float(stamp) < CACHE_TTL_SECONDS
    except (TypeError, ValueError):
        return False


def _write_cache(name: str, blob: dict[str, Any]) -> None:
    try:
        atomic_write(_cache_file(name), json.dumps(blob).encode("utf-8"))
    except OSError:
        pass


def refresh_in_background(cfg: Config) -> threading.Thread:
    thread = threading.Thread(target=refresh, args=(cfg,), daemon=True)
    thread.start()
    return thread


def _float_or_none(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _price_from_list(values: Any, source: str) -> Price:
    """[input, output] or [input, output, cache_read, cache_write] (the last two may be null)."""
    extra = list(values[2:4]) + [None, None]
    return Price(
        float(values[0]),
        float(values[1]),
        source,
        _float_or_none(extra[0]),
        _float_or_none(extra[1]),
    )


class Catalog:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._kunji = (_read_cache("kunji_prices.json") or {}).get("prices", {})
        self._openrouter = (_read_cache("openrouter_prices.json") or {}).get("prices", {})
        self._or_norm: dict[str, list[float | None]] = {}
        for key, value in self._openrouter.items():
            self._or_norm.setdefault(normalize(key), value)
        self._context: dict[str, int] = {}
        self._context_norm: dict[str, int] = {}
        self._context_sig: tuple[int, int] | None | bool = False  # False: never loaded
        self._load_context()

    def _load_context(self) -> None:
        """(Re)read context sizes when the cache file changed, e.g. after a background refresh."""
        try:
            stat = _cache_file("openrouter_prices.json").stat()
            sig: tuple[int, int] | None = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            sig = None
        if sig == self._context_sig:
            return
        self._context_sig = sig
        raw = (_read_cache("openrouter_prices.json") or {}).get("context", {})
        self._context = {}
        for key, value in (raw if isinstance(raw, dict) else {}).items():
            length = _positive_int(value)
            if length is not None:
                self._context[key] = length
        self._context_norm = {}
        for key, length in self._context.items():
            self._context_norm.setdefault(normalize(key), length)

    def context_for(self, provider_id: str, model: str, prefix: str | None = None) -> int | None:
        """Context window in tokens: your config override, else OpenRouter's list, else None."""
        limits = self.cfg.get("context_limits") or {}
        if isinstance(limits, dict):
            own = _positive_int(limits.get(f"{provider_id}:{model}"))
            if own is not None:
                return own
        if prefix is None:
            return None
        self._load_context()
        or_id = model if prefix == "" else f"{prefix}/{model}"
        return self._context.get(or_id) or self._context_norm.get(normalize(or_id))

    def supports_images(
        self, provider_id: str, model: str, prefix: str | None = None
    ) -> bool | None:
        """False when OpenRouter's list says the model cannot read images, else None (unknown).

        Never returns True: a model missing from the list may still accept images, so the
        request is tried and the provider's refusal is explained instead (see engine).
        """
        if prefix is None:
            return None
        raw = (_read_cache("openrouter_prices.json") or {}).get("text_only", [])
        if not isinstance(raw, list):
            return None
        or_id = model if prefix == "" else f"{prefix}/{model}"
        wanted = {or_id, normalize(or_id)}
        known = {str(k) for k in raw} | {normalize(str(k)) for k in raw}
        return False if wanted & known else None

    def price_for(self, provider_id: str, model: str, prefix: str | None = None) -> Price | None:
        ref = f"{provider_id}:{model}"
        user = (self.cfg.get("pricing") or {}).get(ref)
        if isinstance(user, dict):
            try:
                return Price(
                    float(user["input"]),
                    float(user["output"]),
                    "your config",
                    _float_or_none(user.get("cache_read")),
                    _float_or_none(user.get("cache_write")),
                )
            except (KeyError, TypeError, ValueError):
                pass
        curated = self._kunji.get(ref)
        if isinstance(curated, list | tuple) and 2 <= len(curated) <= 4:
            return _price_from_list(curated, "kunji catalog")

        if prefix is None:
            return None
        or_id = model if prefix == "" else f"{prefix}/{model}"
        hit = self._openrouter.get(or_id) or self._or_norm.get(normalize(or_id))
        if hit:
            return _price_from_list(hit, "openrouter")
        return None

    def cost(
        self,
        provider_id,
        model,
        prefix,
        input_tokens,
        output_tokens,
        cached_tokens: int = 0,
        cache_write_tokens: int = 0,
    ) -> float | None:
        price = self.price_for(provider_id, model, prefix)
        if price is None:
            return None
        return price.cost(input_tokens, output_tokens, cached_tokens, cache_write_tokens)


# Money formatting ---------------------------------------------------------------
# Letter-only prefixes carry a trailing space so the amount stays readable ("Rp 1,000").
_SYMBOLS = {
    "USD": "$",
    "INR": "₹",
    "EUR": "€",
    "GBP": "£",
    "JPY": "¥",
    "BRL": "R$",
    "CNY": "CN¥",
    "KRW": "₩",
    "IDR": "Rp ",
    "AUD": "A$",
    "CAD": "C$",
    "CHF": "CHF ",
    "SGD": "S$",
    "AED": "AED ",
    "PKR": "Rs ",
    "BDT": "৳",
    "NGN": "₦",
    "TRY": "₺",
    "RUB": "₽",
}
# Currencies without a minor unit: amounts of 1 or more show no decimals.
_ZERO_DECIMAL = {"JPY", "KRW", "IDR"}


def to_display(cfg: Config, usd: float) -> float:
    try:
        rate = float(cfg.get("display.usd_rate", 1.0))
    except (TypeError, ValueError):
        rate = 1.0
    return usd * (rate if rate > 0 else 1.0)


def fmt_money(cfg: Config, usd: float | None, *, display_amount: float | None = None) -> str:
    if usd is None and display_amount is None:
        return "—"
    currency = str(cfg.get("display.currency", "USD")).upper()
    symbol = _SYMBOLS.get(currency, currency + " ")
    amount = display_amount if display_amount is not None else to_display(cfg, usd or 0.0)
    if amount == 0:
        return f"{symbol}0"
    if amount < 0.0001:
        return f"<{symbol}0.0001"
    if amount < 0.01:
        return f"{symbol}{amount:.4f}"
    if currency in _ZERO_DECIMAL and amount >= 1:
        return f"{symbol}{amount:,.0f}"
    return f"{symbol}{amount:,.2f}"

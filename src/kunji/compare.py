"""Send one prompt to several models at once and compare speed, cost and answers."""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field

from rich.console import Console, ConsoleOptions, Group, RenderableType, RenderResult
from rich.live import Live
from rich.markdown import Markdown
from rich.padding import Padding
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from kunji import keystore
from kunji.catalog import Catalog, fmt_money, refresh_in_background
from kunji.config import Config
from kunji.engine import TurnResult, stream_turn
from kunji.providers import Message, ProviderError, resolve_ref
from kunji.providers.registry import all_specs, expand_alias, key_for
from kunji.ui import Column, Frame, ResponsiveTable, answer, fmt_elapsed, get_console, hint


@dataclass
class Lane:
    ref: str
    started: float = field(default_factory=time.monotonic)
    chars: int = 0
    result: TurnResult | None = None
    error: str | None = None
    error_hint: str = ""

    @property
    def done(self) -> bool:
        return self.result is not None or self.error is not None


class LanesView:
    def __init__(self, lanes: list[Lane]):
        self.lanes = lanes
        self.spinner = Spinner("dots", style="k.accent")

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        for lane in self.lanes:
            grid = Table.grid(padding=(0, 1))
            grid.add_column(width=1, no_wrap=True)
            grid.add_column(overflow="ellipsis", no_wrap=True)
            if lane.result:
                r = lane.result
                info = f"{fmt_elapsed(r.elapsed)} · {r.usage.output_tokens:,} tok"
                grid.add_row(
                    Text("✓", style="k.ok"), Text.assemble(lane.ref, ("  " + info, "k.dim"))
                )
            elif lane.error:
                grid.add_row(
                    Text("✗", style="k.err"), Text.assemble(lane.ref, ("  " + lane.error, "k.err"))
                )
            else:
                elapsed = fmt_elapsed(time.monotonic() - lane.started)
                grid.add_row(self.spinner, Text.assemble(lane.ref, (f"  {elapsed}", "k.dim")))
            yield grid


WIDE_MIN = 140  # terminal columns needed to put answers side by side
MAX_ACROSS = 3  # answers per row in the wide layout


def meta_line(cfg: Config, r: TurnResult) -> Text:
    approx = "~" if r.usage.estimated else ""
    return Text(
        f"{fmt_elapsed(r.elapsed)} · {approx}{r.usage.input_tokens:,} in · "
        f"{approx}{r.usage.output_tokens:,} out · {fmt_money(cfg, r.cost_usd)}",
        style="k.dim",
    )


def answer_rows(count: int) -> list[int]:
    """How many answers go in each row: up to 3, split evenly (4 becomes 2 + 2)."""
    rows = -(-count // MAX_ACROSS)
    base, extra = divmod(count, rows)
    return [base + (1 if i < extra else 0) for i in range(rows)]


class AnswerColumns:
    """Answers side by side on wide terminals, stacked frames otherwise.

    The wide layout follows the terminal width, not ``display.max_width`` (whose default of
    100 would otherwise make it unreachable). The stacked layout keeps honouring the cap.
    """

    def __init__(self, cfg: Config, results: list[TurnResult]):
        self.cfg = cfg
        self.results = results

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        if options.max_width < WIDE_MIN or len(self.results) < 2:
            for r in self.results:
                yield Frame(answer(r.text), title=r.ref)
                yield Padding(meta_line(self.cfg, r), (0, 0, 1, 2))
            return
        start = 0
        for n in answer_rows(len(self.results)):
            row = self.results[start : start + n]
            start += n
            yield self._row(console, options, row)

    def _row(
        self, console: Console, options: ConsoleOptions, row: list[TurnResult]
    ) -> RenderableType:
        gap = 1
        width = (options.max_width - gap * (len(row) - 1)) // len(row)

        def frame(r: TurnResult, height: int | None = None) -> Frame:
            body = Group(Markdown(r.text, code_theme="monokai"), Text(""), meta_line(self.cfg, r))
            return Frame(body, title=r.ref, width=width, height=height, padding=(0, 1))

        tallest = max(len(console.render_lines(frame(r), options, pad=False)) for r in row)
        grid = Table.grid(padding=(0, gap, 1, 0))
        for _ in row:
            grid.add_column(width=width)
        grid.add_row(*[frame(r, tallest) for r in row])
        return grid


def default_refs(cfg: Config, limit: int = 3) -> list[str]:
    refs = []
    default = str(cfg.get("default_model") or "").strip()
    if default:
        try:
            default = expand_alias(cfg, default)
        except ProviderError:
            pass  # keep the raw text so the lane reports the broken alias
        refs.append(default)
    for pid, spec in all_specs(cfg).items():
        model = cfg.provider_entry(pid).get("default_model")
        if not model or (spec.needs_key and not key_for(spec)[0]):
            continue
        refs.append(f"{pid}:{model}")
    return list(dict.fromkeys(refs))[:limit]


def collect_lanes(cfg: Config, prompt: str, refs: list[str], *, live: bool = True) -> list[Lane]:
    """Send the prompt to every model at once and wait for all of them.

    With `live=False` nothing is printed. Both the table output and --json use this."""
    refresh_in_background(cfg)
    catalog = Catalog(cfg)
    lanes = [Lane(ref) for ref in refs]
    messages = [Message("user", prompt)]

    def work(lane: Lane) -> None:
        secret: str | None = None
        try:
            spec, model = resolve_ref(cfg, lane.ref)
            secret = key_for(spec)[0]
            lane.result = stream_turn(
                cfg,
                spec,
                model,
                messages,
                catalog=catalog,
                on_text=lambda t: setattr(lane, "chars", lane.chars + len(t)),
            )
        except ProviderError as exc:
            lane.error = keystore.redact(exc.message, secret)
            lane.error_hint = exc.hint
        except Exception as exc:  # noqa: BLE001 - one lane failing must not break the others
            lane.error = keystore.redact(str(exc), secret) or type(exc).__name__

    threads = [threading.Thread(target=work, args=(lane,), daemon=True) for lane in lanes]
    if live:
        with Live(LanesView(lanes), console=get_console(), refresh_per_second=12, transient=False):
            for t in threads:
                t.start()
            while not all(lane.done for lane in lanes):
                time.sleep(0.05)
    else:
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    return lanes


def _json_number(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return round(value, 8)


def compare_json(prompt: str, lanes: list[Lane]) -> dict:
    """The --json payload: one entry per model, in the order they were asked for.

    `model` is the `provider:model` that answered (a bare provider name resolves to its
    saved default model); `requested` is what was asked for. If the model could not be
    resolved or failed, `model` repeats `requested`.

    Costs are numeric USD (`null` when the price is unknown). A model that failed has
    `"ok": false`, an `error` (keys already removed), and `null` for the rest."""
    models = []
    for lane in lanes:
        r = lane.result
        models.append(
            {
                "model": lane.ref if r is None else r.ref,
                "requested": lane.ref,
                "ok": r is not None,
                "answer": None if r is None else r.text,
                "error": lane.error,
                "elapsed_seconds": None if r is None else round(r.elapsed, 3),
                "input_tokens": None if r is None else r.usage.input_tokens,
                "output_tokens": None if r is None else r.usage.output_tokens,
                "tokens_estimated": None if r is None else r.usage.estimated,
                "cost_usd": None if r is None else _json_number(r.cost_usd),
                "interrupted": None if r is None else r.interrupted,
            }
        )
    return {"prompt": prompt, "models": models}


def run_compare(cfg: Config, prompt: str, refs: list[str]) -> list[Lane]:
    console = get_console()
    lanes = collect_lanes(cfg, prompt, refs)
    console.print()

    for lane in lanes:
        if lane.error_hint:
            hint(f"  {lane.ref}: {lane.error_hint}")
    if any(lane.error_hint for lane in lanes):
        console.print()

    answered = [lane.result for lane in lanes if lane.result and lane.result.text]
    if answered:
        console.print(AnswerColumns(cfg, answered))

    ok = [lane.result for lane in lanes if lane.result]
    if len(ok) >= 2:
        fastest = min(ok, key=lambda r: r.elapsed)
        priced = [r for r in ok if r.cost_usd is not None]
        rows = []
        for r in sorted(ok, key=lambda r: r.elapsed):
            badges = []
            if r is fastest:
                badges.append("fastest")
            if priced and r is min(priced, key=lambda x: x.cost_usd or 0):
                badges.append("cheapest")
            rows.append(
                [
                    r.ref,
                    fmt_elapsed(r.elapsed),
                    f"{r.usage.output_tokens:,}",
                    fmt_money(cfg, r.cost_usd),
                    Text(" ".join(badges), style="k.ok"),
                ]
            )
        console.print(
            ResponsiveTable(
                [
                    Column("Model", min_width=12, ratio=1),
                    Column("Time", min_width=5, justify="right"),
                    Column("Tokens", priority=2, min_width=6, justify="right"),
                    Column("Cost", priority=1, min_width=6, justify="right"),
                    Column("", priority=3, min_width=8),
                ],
                rows,
                title="Compare",
                compact=True,
            )
        )
    elif not ok:
        hint("  No model answered. Check keys with: kunji keys test")
    return lanes

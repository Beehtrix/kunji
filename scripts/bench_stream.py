"""Measure how long StreamView takes to draw one live frame while a long answer streams in.

    python scripts/bench_stream.py [--tokens 2000 5000 10000] [--width 100] [--height 40]

A fake answer is fed in token by token. One frame is drawn every `--per-frame` tokens (about what
a 12 fps live view sees at 150 tokens/s). Reports mean / p95 / max milliseconds per frame, and the
total render time, for four kinds of answer.
"""

from __future__ import annotations

import argparse
import io
import platform
import statistics
import time

from rich.console import Console

from kunji.ui.components import StreamView
from kunji.ui.theme import THEME

PROSE = (
    "Streaming answers are redrawn many times a second, so the cost of a single redraw "
    "matters a lot. Here is **some bold text**, `inline code`, and a [link](https://x.y).\n\n"
)
CODE_LINE = "    result = compute_value(index, offset=index * 2)  # a fairly ordinary line\n"
LIST = (
    "A short intro sentence before the next list.\n\n"
    + "".join(
        f"{i}. item {i}\n   - nested point a\n   - nested point b with `code`\n"
        for i in range(1, 9)
    )
    + "\n"
)
TABLE_HEAD = "| name | value | note |\n|------|-------|------|\n"
TABLE_ROW = "| row{i} | {i} | some words here |\n"
TABLE_ROWS = 15  # rows per table; a sentence separates tables


def build(kind: str, tokens: int) -> str:
    """Build text of roughly `tokens` tokens (about 4 characters each)."""
    target = tokens * 4
    out: list[str] = []
    size = 0
    if kind == "prose":
        while size < target:
            out.append(PROSE)
            size += len(PROSE)
    elif kind == "code":
        out.append("Here is the code:\n\n```python\n")
        while size < target:
            out.append(CODE_LINE)
            size += len(CODE_LINE)
        out.append("```\n")
    elif kind == "lists":
        while size < target:
            out.append(LIST)
            size += len(LIST)
    elif kind == "table":
        i = 0
        while size < target:
            section = "A sentence before the next table.\n\n" + TABLE_HEAD
            section += "".join(TABLE_ROW.format(i=i + j) for j in range(TABLE_ROWS)) + "\n"
            out.append(section)
            size += len(section)
            i += TABLE_ROWS
    return "".join(out)


def chunks(text: str, tokens: int, per_frame: int) -> list[str]:
    step = max(1, len(text) // max(1, tokens // per_frame))
    return [text[i : i + step] for i in range(0, len(text), step)]


def bench(kind: str, tokens: int, per_frame: int, width: int, height: int) -> list[float]:
    console = Console(
        file=io.StringIO(), width=width, height=height, force_terminal=True, theme=THEME
    )
    view = StreamView()
    times: list[float] = []
    for piece in chunks(build(kind, tokens), tokens, per_frame):
        view.text += piece
        start = time.perf_counter()
        console.render_lines(view, console.options.update(height=None), pad=False)
        times.append((time.perf_counter() - start) * 1000)
    return times


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tokens", type=int, nargs="+", default=[2000, 5000, 10000])
    ap.add_argument("--per-frame", type=int, default=12)
    ap.add_argument("--width", type=int, default=100)
    ap.add_argument("--height", type=int, default=40)
    args = ap.parse_args()
    print(
        f"python {platform.python_version()} on {platform.platform()}, {args.width}x{args.height}"
    )
    heads = ("kind", "tokens", "frames", "mean ms", "p95 ms", "max ms", "total s")
    print(f"{heads[0]:8}" + "".join(f"{h:>10}" for h in heads[1:]))
    for kind in ("prose", "code", "lists", "table"):
        for tokens in args.tokens:
            t = bench(kind, tokens, args.per_frame, args.width, args.height)
            p95 = sorted(t)[int(len(t) * 0.95) - 1]
            print(
                f"{kind:8}{tokens:>10}{len(t):>10}{statistics.mean(t):>10.2f}"
                f"{p95:>10.2f}{max(t):>10.2f}{sum(t) / 1000:>9.2f}"
            )


if __name__ == "__main__":
    main()

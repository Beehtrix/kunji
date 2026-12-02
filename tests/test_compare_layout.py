import pytest
from rich.console import Console

from kunji.compare import WIDE_MIN, AnswerColumns, answer_rows
from kunji.config import Config
from kunji.engine import TurnResult
from kunji.providers import BUILTIN
from kunji.providers.base import Usage
from kunji.ui.theme import THEME

LONG = "\n\n".join(f"Paragraph {i} " + "word " * 30 for i in range(4))


def make_results(n: int, long_first: bool = False) -> list[TurnResult]:
    spec = BUILTIN["ollama"]
    return [
        TurnResult(
            spec=spec,
            model=f"model-{i}",
            text=(LONG if long_first and i == 0 else f"**Answer {i}**\n\n- one\n- two"),
            usage=Usage(input_tokens=10, output_tokens=20),
            cost_usd=None,
            elapsed=1.5 + i,
        )
        for i in range(n)
    ]


def render(width: int, results: list[TurnResult]) -> str:
    console = Console(theme=THEME, width=width, record=True, force_terminal=False, height=40)
    console.print(AnswerColumns(Config.load(), results))
    return console.export_text()


@pytest.mark.parametrize(
    "count,expected", [(2, [2]), (3, [3]), (4, [2, 2]), (5, [3, 2]), (7, [3, 2, 2])]
)
def test_answer_rows(count, expected):
    assert answer_rows(count) == expected


@pytest.mark.parametrize("width", [80, 100, WIDE_MIN - 1])
def test_stacked_below_wide_threshold(width):
    text = render(width, make_results(3))
    assert max(len(line) for line in text.splitlines()) <= width
    # One model title per frame, each on its own line.
    lines = [ln for ln in text.splitlines() if "ollama:model-" in ln]
    assert len(lines) == 3 and all(ln.count("ollama:model-") == 1 for ln in lines)


# Rich's legacy Windows console reports one column less than requested, so WIDE_MIN itself
# renders stacked there; WIDE_MIN + 1 is the narrowest width that is wide on every console.
@pytest.mark.parametrize("width", [WIDE_MIN + 1, 200])
@pytest.mark.parametrize("count", [2, 3])
def test_side_by_side_when_wide(width, count):
    text = render(width, make_results(count))
    assert max(len(line) for line in text.splitlines()) <= width
    title_line = next(ln for ln in text.splitlines() if "ollama:model-0" in ln)
    assert all(f"ollama:model-{i}" in title_line for i in range(count))


def test_wide_columns_have_equal_height_and_full_text():
    text = render(160, make_results(2, long_first=True))
    assert "Paragraph 3" in text
    border_rows = [ln for ln in text.splitlines() if ln.startswith("└")]
    assert len(border_rows) == 1  # both panels end on the same row


def test_four_answers_wrap_into_two_rows():
    text = render(160, make_results(4))
    tops = [ln for ln in text.splitlines() if ln.startswith("┌")]
    assert len(tops) == 2
    assert tops[0].count("┌") == 2


def test_single_answer_stays_stacked_even_when_wide():
    text = render(200, make_results(1))
    assert text.count("┌") == 1


def test_wide_columns_wrap_long_lines_instead_of_truncating():
    results = make_results(3)
    results[0].text = " ".join(f"w{i}" for i in range(120)) + " FINALWORD"
    lines = render(140, results).splitlines()
    assert any("FINALWORD" in ln for ln in lines)
    assert not any(ln.rstrip("│ ").endswith("…") for ln in lines)
    first = next(i for i, ln in enumerate(lines) if "w0 " in ln)
    last = next(i for i, ln in enumerate(lines) if "FINALWORD" in ln)
    assert last - first >= 3  # the answer took several wrapped lines


def test_run_compare_shows_answers_side_by_side_after_the_lanes(monkeypatch):
    """The race lanes (collect_lanes) and the side-by-side answers work together."""
    from kunji import compare

    console = Console(theme=THEME, width=160, record=True, force_terminal=False, height=40)
    monkeypatch.setattr(compare, "get_console", lambda: console)
    results = make_results(2)
    lanes = [compare.Lane(r.ref, result=r) for r in results]
    monkeypatch.setattr(compare, "collect_lanes", lambda cfg, prompt, refs, **kw: lanes)

    assert compare.run_compare(Config.load(), "hi", [r.ref for r in results]) == lanes

    text = console.export_text()
    answer_line = next(line for line in text.splitlines() if "Answer 0" in line)
    assert "Answer 1" in answer_line  # same row, so side by side
    assert "Compare" in text  # the summary table still follows

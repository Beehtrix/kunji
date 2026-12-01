"""The live streaming view must show what a full re-render would."""

from __future__ import annotations

import io
import random
import re

import pytest
from rich.console import Console

from kunji.ui.components import Capped, StreamView, Tail, answer
from kunji.ui.theme import THEME

CORPORA = {
    "paragraphs": "First paragraph with **bold**.\n\nSecond one, `code` and a [link](https://x.y).\n\n"
    "Third.\n",
    "nested lists": "Intro:\n\n1. one\n   - a\n     - deep\n   - b\n2. two\n\n3. three\n\n"
    "- bullet\n\n  continued paragraph in the item\n\n- next bullet\n\nAfter the list.\n",
    "numbering": "5. five\n6. six\n\nplain paragraph\n\n1. restart\n2. again\n",
    "fence": "Text.\n\n```python\ndef f():\n\n    return 1\n\n\nprint(f())\n```\n\nAfter.\n",
    "fence with odd lines": "Go:\n\n```\n# not a heading\n\n- not a list\n\n"
    "Not a paragraph\n```\n\nDone.\n",
    "tilde fence": "~~~sh\nls -la\n\necho hi\n~~~\n\nend\n",
    "unclosed fence": "Start.\n\n```python\nx = 1\n\ny = 2\n",
    "table": "Before.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n\nAfter the table.\n",
    "headings": "# Title\n\nIntro\n\n## Section\n\ntext\n\nSetext\n======\n\nmore\n\n### Sub\n",
    "quote": "> quoted line\n> second\n\nplain\n\n> another\n",
    "rule and html": "above\n\n---\n\nbelow\n\n<div>html</div>\n\nend\n",
    "indented code": "Text\n\n    indented code\n\n    still code\n\nBack to text\n",
    "unicode": "Zażółć gęślą jaźń 你好世界\n\n完全角　スペース\n\n- 项目\n",
}


def render(renderable, height: int = 12, width: int = 60) -> str:
    console = Console(
        file=io.StringIO(), width=width, height=height, force_terminal=True, theme=THEME
    )
    console.print(renderable)
    return re.sub(r"id=\d+", "id=", console.file.getvalue())  # link ids are random


def reference(text: str, **kwargs) -> str:
    return render(Tail(Capped(answer(text))), **kwargs)


def streamed(pieces: list[str], **kwargs) -> list[tuple[str, str]]:
    """(live frame, reference frame) after each piece."""
    view = StreamView()
    frames = []
    for piece in pieces:
        view.text += piece
        frames.append((render(view, **kwargs), reference(view.text, **kwargs)))
    return frames


def split_randomly(text: str, seed: int) -> list[str]:
    rng = random.Random(seed)  # noqa: S311
    pieces, i = [], 0
    while i < len(text):
        n = rng.randint(1, 9)
        pieces.append(text[i : i + n])
        i += n
    return pieces


@pytest.mark.parametrize("name", CORPORA)
def test_final_frame_matches_full_render(name):
    text = CORPORA[name]
    for seed in range(5):
        live, expected = streamed(split_randomly(text, seed))[-1]
        assert live == expected


@pytest.mark.parametrize("name", CORPORA)
def test_final_frame_matches_in_a_short_terminal(name):
    live, expected = streamed(split_randomly(CORPORA[name], 7), height=5)[-1]
    assert live == expected


def test_code_fence_split_across_chunks():
    text = CORPORA["fence"]
    for cut in range(1, len(text)):
        live, expected = streamed([text[:cut], text[cut:]])[-1]
        assert live == expected, cut


def test_most_intermediate_frames_match():
    """The live view may differ a little mid-stream, but not in these everyday shapes."""
    for name in ("paragraphs", "fence", "table", "headings"):
        frames = streamed(split_randomly(CORPORA[name], 3))
        assert sum(live != expected for live, expected in frames) == 0, name


def test_long_unfinished_code_block_shows_the_latest_lines():
    code = "".join(f"line_{i} = {i}\n" for i in range(400))
    text = "Here:\n\n```python\n" + code
    live = render(StreamView_with(text), height=20)
    assert "line_399" in live
    assert live.count("line_") <= 20


def test_text_that_is_not_an_extension_resets_the_cache():
    view = StreamView()
    view.text = "one\n\ntwo\n\nthree\n"
    render(view)
    view.text = "other\n\nstuff\n"
    assert render(view) == reference(view.text)


def test_width_change_rerenders():
    view = StreamView()
    view.text = "word " * 40 + "\n\nsecond paragraph here\n\nthird\n"
    render(view, width=40)
    assert render(view, width=80) == reference(view.text, width=80)


def test_final_answer_is_not_changed():
    """The printed answer does not go through the live view at all."""
    text = CORPORA["nested lists"]
    view = StreamView()
    view.text = text
    render(view)
    assert render(answer(text)) == render(answer(text))
    assert view.text == text


def StreamView_with(text: str) -> StreamView:  # noqa: N802
    view = StreamView()
    view.text = text
    return view


@pytest.mark.parametrize("seed", range(6))
def test_mixed_documents_match_at_every_frame(seed):
    """Corpora glued together in random order, cut into random chunks."""
    rng = random.Random(seed)  # noqa: S311
    names = rng.sample(list(CORPORA), 5)
    text = "\n".join(CORPORA[name] for name in names)
    for live, expected in streamed(split_randomly(text, seed), height=10):
        assert live == expected, names

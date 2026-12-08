"""Property-based tests for the SSE parser, `iter_sse_data()`.

The parser yields the payload of every `data:` line (one item per line, not per event),
with surrounding whitespace removed. Comments, blank lines and other fields are skipped.
"""

import time

import httpx
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from kunji.providers.base import iter_sse_data

PROFILE = settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])

# Payload text without line terminators of any kind (LF, CR, and the Unicode ones that
# str.splitlines() honours), and without edge whitespace the parser strips.
_NO_EOL = st.characters(blacklist_characters="\r\n", blacklist_categories=("Cs",))
payload = st.text(_NO_EOL, max_size=40).map(str.strip)
eol = st.sampled_from(["\n", "\r\n", "\r"])
space = st.sampled_from(["", " "])


class ByteStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks

    def __iter__(self):
        yield from self.chunks


def parse(chunks: list[bytes]) -> list[str]:
    return list(iter_sse_data(httpx.Response(200, stream=ByteStream(chunks))))


def split_at(data: bytes, cuts: list[int]) -> list[bytes]:
    points = sorted({c % (len(data) + 1) for c in cuts} | {0, len(data)})
    return [data[a:b] for a, b in zip(points, points[1:], strict=False)]


noise_line = st.one_of(
    st.just(""),
    payload.map(lambda t: ":" + t),
    payload.filter(lambda t: not t.startswith("data")).map(lambda t: "event: " + t),
)


@st.composite
def stream(draw):
    """Return (encoded bytes, expected payloads)."""
    expected: list[str] = []
    out = ""
    for _ in range(draw(st.integers(0, 12))):
        if draw(st.booleans()):
            text = draw(payload)
            expected.append(text)
            out += "data:" + draw(space) + text + draw(eol)
        else:
            out += draw(noise_line) + draw(eol)
    if draw(st.booleans()):
        out += draw(eol)  # blank line dispatching the last event
    return out.encode(), expected


@PROFILE
@given(stream(), st.lists(st.integers(0, 10_000), max_size=20))
def test_roundtrip_any_chunking(case, cuts):
    data, expected = case
    assert parse(split_at(data, cuts)) == expected


@PROFILE
@given(stream())
def test_byte_by_byte(case):
    data, expected = case
    assert parse([data[i : i + 1] for i in range(len(data))]) == expected


@PROFILE
@given(st.lists(st.binary(max_size=40), max_size=10))
def test_junk_bytes_never_crash(chunks):
    try:
        out = parse(chunks)
    except UnicodeDecodeError:
        return  # invalid UTF-8 is reported by httpx's decoder, not a hang or a parser bug
    assert all(isinstance(x, str) for x in out)


@PROFILE
@given(st.lists(st.text(max_size=40), max_size=10))
def test_junk_text_never_crashes(chunks):
    out = parse([c.encode() for c in chunks])
    assert all(isinstance(x, str) for x in out)


def test_unicode_line_separators_stay_inside_payload():
    # Regression: httpx's iter_lines() splits on these, cutting a JSON payload in two.
    for ch in ("\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c"):
        data = f'data: {{"t": "a{ch}b"}}\n\n'.encode()
        assert parse([data]) == [f'{{"t": "a{ch}b"}}']


def test_long_line_delivered_one_byte_at_a_time_is_linear():
    body = b"data: " + b"x" * 200_000 + b"\r\n"
    response = httpx.Response(200, content=(body[i : i + 1] for i in range(len(body))))
    start = time.perf_counter()
    assert list(iter_sse_data(response)) == ["x" * 200_000]
    # Rescanning the pending line on every chunk took minutes; linear takes well under a second.
    assert time.perf_counter() - start < 10


# Tool-call streams: the parsed calls must not depend on how the bytes were chunked ----------

from hypothesis import strategies as _st  # noqa: E402

from kunji.providers import BUILTIN, make_provider  # noqa: E402

_ARGS = _st.dictionaries(
    _st.text("abcxyz", min_size=1, max_size=4), _st.text(max_size=8), max_size=3
)


@PROFILE
@given(
    _st.lists(_ARGS, min_size=1, max_size=3),
    _st.lists(_st.integers(0, 10_000), max_size=20),
    _st.integers(1, 6),
)
def test_tool_calls_any_chunking(all_args, cuts, piece):
    import json

    events = []
    for i, args in enumerate(all_args):
        text = json.dumps(args)
        pieces = [text[k : k + piece] for k in range(0, len(text), piece)] or [""]
        head = {"index": i, "id": f"c{i}", "function": {"name": "t", "arguments": ""}}
        events.append({"choices": [{"delta": {"tool_calls": [head]}}]})
        for part in pieces:
            frag = {"index": i, "function": {"arguments": part}}
            events.append({"choices": [{"delta": {"tool_calls": [frag]}}]})
    events.append({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
    data = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    chunks = split_at(data.encode(), cuts)

    def handler(request):
        return httpx.Response(200, stream=ByteStream(chunks))

    from kunji.providers import Message

    p = make_provider(
        BUILTIN["openai"], api_key="sk-test-1234567890", transport=httpx.MockTransport(handler)
    )
    got = [e.tool_call for e in p.stream("m", [Message("user", "x")]) if e.tool_call]
    assert [(c.id, c.arguments, c.error) for c in got] == [
        (f"c{i}", a, None) for i, a in enumerate(all_args)
    ]

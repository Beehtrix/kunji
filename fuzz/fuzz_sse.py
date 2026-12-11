"""Fuzz the SSE stream parser with arbitrary bytes, split into arbitrary chunks."""

import sys

import atheris

with atheris.instrument_imports():
    import httpx

    from kunji.providers.base import iter_sse_data


class ByteStream(httpx.SyncByteStream):
    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks

    def __iter__(self):
        yield from self.chunks


def test_one_input(data: bytes) -> None:
    fdp = atheris.FuzzedDataProvider(data)
    chunks = []
    while fdp.remaining_bytes():
        chunks.append(fdp.ConsumeBytes(fdp.ConsumeIntInRange(1, 64)))
    response = httpx.Response(200, stream=ByteStream(chunks))
    for item in iter_sse_data(response):
        if not isinstance(item, str):
            raise AssertionError(f"parser yielded {type(item).__name__}, not str")


def main() -> None:
    atheris.Setup(sys.argv, test_one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()

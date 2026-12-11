"""Fuzz keystore.redact(): a key must never survive redaction, whatever text surrounds it."""

import sys

import atheris

with atheris.instrument_imports():
    from kunji import keystore


def test_one_input(data: bytes) -> None:
    fdp = atheris.FuzzedDataProvider(data)
    # Keys look like printable ASCII tokens; at least 8 characters, or redact() skips them.
    key = "".join(chr(33 + b % 94) for b in fdp.ConsumeBytes(fdp.ConsumeIntInRange(8, 64)))
    if len(key) < 8:
        return
    before = fdp.ConsumeUnicodeNoSurrogates(200)
    after = fdp.ConsumeUnicodeNoSurrogates(200)
    text = before + key + after
    out = keystore.redact(text, key)
    if key in out:
        raise AssertionError(f"key survived redaction: {out!r}")


def main() -> None:
    atheris.Setup(sys.argv, test_one_input)
    atheris.Fuzz()


if __name__ == "__main__":
    main()

# Fuzz targets

Coverage-guided fuzzing with [Atheris](https://github.com/google/atheris). Each target feeds
random bytes to one piece of kunji that reads untrusted input and fails on a crash or a broken
promise:

| Target | What it checks |
|---|---|
| `fuzz_redact.py` | `keystore.redact()` never lets a key through, whatever text surrounds it |
| `fuzz_sse.py` | the SSE stream parser never crashes on bytes a provider (or a proxy) sends |

The Fuzz workflow (`.github/workflows/fuzz.yml`) runs each one for a short time on pull requests
that touch them and longer once a week. Run one locally (Linux, Python 3.12+):

```bash
python -m pip install --require-hashes -r requirements/fuzz.txt
python -m pip install -e .
python fuzz/fuzz_redact.py -max_total_time=60
```

A crash writes a `crash-*` file; replay it with `python fuzz/fuzz_redact.py crash-<id>`.
The Hypothesis property tests in `tests/` cover the same code on every CI run.

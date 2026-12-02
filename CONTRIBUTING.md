# Contributing to kunji

Thanks for helping! Small, focused pull requests are the easiest to review.

## Setup

```bash
git clone https://github.com/testwithsuraj/kunji
cd kunji
python -m venv .venv
# Windows: .venv\\Scripts\\activate    macOS/Linux: source .venv/bin/activate
python -m pip install -e ".[dev]"
kunji --version
```

Use a throwaway home so you don't touch your real config:

```bash
# macOS/Linux
export KUNJI_HOME=/tmp/kunji-dev
# Windows (PowerShell)
$env:KUNJI_HOME = "$env:TEMP\\kunji-dev"
:: Windows (Command Prompt, cmd.exe)
set "KUNJI_HOME=%TEMP%\kunji-dev"
```

Each setting lasts only for the current terminal window.

## Picking an issue

1. Find an issue labelled [`good first issue`](https://github.com/testwithsuraj/kunji/labels/good%20first%20issue)
   (or `medium` / `hard` once you know the codebase).
2. Comment **`/assign`** on an open issue to assign it to yourself immediately. If it's already
   assigned, choose another issue or ask a maintainer. Once assigned, you can start working.
3. Can't finish it? Comment **`/unassign`** to release it so someone else can pick it up.

When you open your pull request, write
`Fixes #<issue number>` in the description and show the output before and after your change.

## Before opening a pull request

```bash
ruff check src tests
ruff format --check src tests   # or: ruff format src tests
mypy                            # type check (only src/kunji/providers and src/kunji/ui so far)
pytest
```

`mypy` reads its settings, including the list of checked folders, from `pyproject.toml`. New
code in those folders must type check; other modules will be added over time.

CI runs the same checks on Windows, macOS and Linux.

## Guidelines

- **Never log, print or store API keys.** Use `keystore.redact()` on any provider error text.
- **No new network calls** without discussing them in an issue first, and every one must be
  documented in `docs/PRIVACY.md` and be possible to switch off.
- **Responsive UI.** New screens use the components in `src/kunji/ui/components.py`
  (`Strip`, `Card`, `ResponsiveTable`, `Frame`, `Steps`). Prefer `Strip` (one-row table) for summaries — it keeps screens short. Check them at 40, 80 and 140 columns.
- **Colours** come from `ui/theme.py` (explicit hex values). Don't use named colours like
  "white" — terminals remap them.
- **Tests** for every new behaviour. Network calls are mocked with `httpx.MockTransport`.
- **Running tests requires no API keys** — all provider network calls are mocked. Just run
  `pytest` from the project root.
- Keep dependencies minimal. New dependencies need a short justification in the PR.

## Adding a provider

1. If it speaks the OpenAI chat-completions format, add a `ProviderSpec` to
   `providers/registry.py` — that's usually all.
2. Otherwise add a class in `providers/` implementing `list_models()` and `stream()`.
3. Add tests with recorded/mocked streaming responses.
4. Add it to the providers table in `README.md`.

A provider that lives in its own package (not in kunji's source) is a plugin. See
`docs/PROVIDER_PLUGINS.md` and `examples/kunji-provider-example`.

## Commit messages

Short imperative subject (`Add xAI provider`, `Fix budget warning on day change`).

## Contributor licence

By submitting a contribution you agree it is licensed under the project's
[Apache-2.0 licence](LICENSE), and you confirm you have the right to submit it. The project
may ask you to sign a lightweight contributor agreement (CLA) via a bot on your first pull
request.

## Code of conduct

This project follows the [Code of Conduct](CODE_OF_CONDUCT.md).

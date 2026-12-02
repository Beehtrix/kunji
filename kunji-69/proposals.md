# kunji #69 proposals (drafts, nothing posted)

Captures: real kunji output from branch `fix-main-ci` (6c188a0, contains upstream/main b215256), temp KUNJI_HOME,
fake env keys, seeded usage and chats, 80 columns. Rendered by Rich `Console(record=True, width=80)` and drawn to PNG
with Pillow (Liberation Mono). It is NOT a screenshot of a real terminal app: say "Rich capture, 80 columns, truecolor, dark theme".
ANSI colours (config show) are drawn with Rich's default ANSI palette; real terminals remap them.
Tools: tools/shot.py, tools/seed.py, tools/run2.py (captures), tools/mock.py (mockups).
No one has commented on #69 yet (0 comments), so no screen is claimed.

## 1. `kunji config show`
Before: 1-config-show-before-80.png  Mockup: 1-config-show-mockup-80.png

### Draft comment
**Screen:** `kunji config show` (Commands > `kunji config show`)

**Now** (Rich capture, 80 columns, dark theme): <before image>

Section headers and numbers use the `ansi_dark` Pygments theme (`palette().syntax_theme` in `ui/theme.py`), so they come out as ANSI blue. On many dark terminals ANSI blue is close to unreadable, and the ground rules ask for hex colours only. Five empty tables (`[providers]`, `[custom_providers]`, `[pricing]`, `[context_limits]`, `[aliases]`) fill the end of the screen, and nothing says how to change a value.

**Proposal** (mockup): <mockup image>
- Hex colours from the palette: headers in accent, strings in warn, numbers and booleans in accent, punctuation dim. Light theme gets its own pair.
- Collapse empty tables into one dim line ("Empty: ..."), and fold long sections ("... 3 more") with a flag to show everything.
- Footer with the file path and `kunji config set <key> <value>`.

Why: readable on any terminal theme, half the height, and the next step is on screen. I'd touch `config_show` in `cli.py` only, plus a small TOML highlighter or a custom Pygments style built from `theme.py`.

## 2. `kunji usage`
Before: 2-usage-before-80.png  Mockup: 2-usage-mockup-80.png

### Draft comment
**Screen:** `kunji usage` (also `--by day`)

**Now** (Rich capture, 80 columns, dark theme, 7 sample requests): <before image>

- The Model column is cut to about 12 to 14 characters (`claude-so...`, `llama-3.3...`, `gpt-4o-mi...`) while Requests, In tok and Out tok keep wide gutters. At 80 columns the model names are the most useful column and the ones you can't read.
- Cost precision changes per row (`$0.069`, `$0.0068`, `$0 +?`), so the column doesn't compare at a glance.
- `Totals` is a second framed card whose chip sits on the top border and touches the column headers. The same chip overlap is visible on every `Strip` with a title.
- `$0 +?` and a footnote about `+?` is hard to decode.

**Proposal** (mockup): <mockup image>
- Give the Model column the spare width (shrink gutters, shorten the `Requests` header to `Req`).
- One cost format: 4 decimals for every cost under $1 (rows, Total and Today), and `no price` in the warn colour instead of `$0 +?`. The hint then names the row it is about.
- Replace the Totals card by one line under a rule inside the same frame: `Total $0.1445 · Today $0.0034 · 7 requests`.

Why: no truncated model names at 80 columns, one block instead of two, and fewer decoding steps. At 40 columns the priority system in `ResponsiveTable` would drop In/Out tok first.

## 3. `kunji providers`
Before: 3-providers-before-80.png  Mockup: 3-providers-mockup-80.png

### Draft comment
**Screen:** `kunji providers`

**Now** (Rich capture, 80 columns, dark theme, keys for openai and groq set via env): <before image>

15 rows, 13 of which say `OpenAI-compatible` in a Type column and `—` in Status. The two providers that work (`KEY SET`) are buried at rows 1 and 4, and the one custom-server hint wraps to a second line.

**Proposal** (mockup): <mockup image>
- Split into **Ready** (with where the key comes from: `env GROQ_API_KEY`, keychain, `local, no key`) and **Not set up**, where ids are listed in dim text without a table.
- Drop the Type column (show it only for non-OpenAI-compatible providers, as part of the Name).
- Short footer with the next step.

Why: the screen answers "what can I use right now?" first. It goes from 20 rows to about 12 and the same grouping works at 40 columns (ids wrap, no table to squeeze).

## 4. `kunji history`
Before: 4-history-before-80.png  Mockup: 4-history-mockup-80.png

### Draft comment
**Screen:** `kunji history` (list)

**Now** (Rich capture, 80 columns, dark theme, 3 sample chats): <before image>

The Title column is cut to about 17 characters (`Refactor this fun...`, `Write a commit me...`) while Model gets 22 and Updated shows an absolute date and time. Titles are how you pick a chat to resume, and they're the least readable part.

**Proposal** (mockup): <mockup image>
- Title takes the spare width (about 28 characters here), Model is dim.
- Updated is relative (`3 min ago`, `yesterday`) using the existing `ago()` in `cli.py`.
- The ID stays in the accent colour as the thing you copy.

Why: you can find the chat you want without `kunji history show`. Applies at 120 columns too, where Title can use the extra room.

## Not proposed (recently changed or fine already)
`compare`, settings form, thinking state, toolbar budget bar and light theme were touched by earlier PRs. `kunji doctor` and the first-run welcome looked fine at 80 columns. `kunji models` with no argument prints only `Which provider?` plus a usage line, which could be a candidate later.

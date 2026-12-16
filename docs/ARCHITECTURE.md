# Architecture

```
src/kunji/
├── cli.py              Typer commands (entry point: kunji.cli:main)
├── chat.py             Interactive chat session + slash commands
├── compare.py          Parallel multi-model compare
├── engine.py           One turn: stream → measure → price → record; fallback chain
├── providers/
│   ├── base.py         ProviderSpec, Message (+ ImagePart), Usage, StreamEvent, ProviderError, SSE helper
│   ├── openai_compat.py  Any OpenAI-compatible API (most providers, Ollama, custom)
│   ├── anthropic.py    Anthropic Messages API
│   ├── plugins.py      Provider plugins: entry point discovery, allow-list, isolation
│   └── registry.py     Built-in providers, custom servers, plugins, "provider:model" refs
├── plugin_api.py       The stable, versioned names a provider plugin may import
├── keystore.py         OS keychain + env vars; mask() and redact()
├── config.py           TOML config, platform paths, atomic writes
├── catalog.py          Prices (your overrides → kunji catalog → OpenRouter), money format
├── usage.py            Local usage ledger (JSONL) and daily budgets
├── checkin.py          PyPI update check; signed cloud check-in client (Ed25519)
├── constants.py        URLs and the public verification keys
└── ui/
    ├── theme.py        Colours (hex only) and the shared Rich console
    ├── components.py   Strip, Card, Frame, ResponsiveTable, Steps, StreamView, Tail…
    └── input.py        prompt_toolkit chat input, questionary pickers
```

## Request flow

```
you type → ChatSession.send()
         → usage.check_budget()            (warn 80% / block 100%)
         → engine.fallback_chain()         [(spec, model), fallbacks…]
         → engine.stream_turn()
              → registry.make_provider()   (key from keystore)
              → Provider.stream()          (SSE → StreamEvent text/usage)
              → StreamView in rich.Live    (spinner → streaming markdown tail)
         → Catalog.cost()                  (price lookup)
         → usage.record()                  (local JSONL)
         → answer + meta line printed
```

### Tool calling (provider layer)

`Provider.stream(..., tools=[ToolSpec…])` lets a model ask for tools. `Message.calls` (assistant)
and `Message.results` (the user-role reply) carry them, and each provider converts them to its own
wire format. A provider emits one `StreamEvent.tool_call` per call, only after its arguments are
complete, so callers never see partial JSON. If the arguments are not valid JSON, `ToolCall.error`
is set and `arguments` is empty; the caller answers with `ToolResult(is_error=True)`. With
`tools=None` (the default) requests are unchanged. Nothing runs tools yet: the loop, approval and
built-in tools come in later steps of issue #61. Design: [design/tools.md](design/tools.md).

### Tool loop (`kunji chat --tools`)

`agent.run_tool_turn()` runs one provider request per step: stream, price and write a ledger row
(`engine.settle_usage` / `record_usage`, shared with `stream_turn`), then answer the calls in
order. The budget is checked before every step (`AgentHooks.budget_ok`), `tools.max_steps` ends
the loop with a Continue/Stop question, and the first request alone may use the fallback chain
(a failure of a later step ends the loop, since another model would use another tool-call id
format). The loop appends the assistant call message and the user-role result message to the
chat as it goes, so a loop that stops early still leaves a valid conversation.

Per call: unknown tool or bad arguments, then the path rules (`tools.check_path`), are answered
without a prompt. Otherwise the user decides (`Decision.ALLOW/ALWAYS/DENY/STOP`; Deny is the
default and nothing runs before the answer). Only `read` tools can be always-allowed, and only in
memory (`ToolSession.always`). `chat_tools.py` holds everything screen-related (the questionary
prompt, `ToolStep` lines, `/tools`, saving and loading tool messages) so `chat.py` only calls in.

### MCP (`mcp_client.py`, `mcp_tools.py`, `mcp_cli.py`)

`mcp_client.McpConnection` wraps the optional official `mcp` SDK (imported lazily): one daemon
thread with its own event loop per server, blocking `start()`, `list_tools()` and
`call_tool(name, args, timeout)`. `mcp_tools` parses `[mcp.servers.*]`, holds the consent rule
(hash of argv in `data/mcp_consent.json`; `start_server` never spawns without it) and wraps each
server tool as a `Tool` of class `unknown` named `server__tool`, which `ToolSession` treats like
any other tool. `chat_tools.start` attaches servers; `mcp_cli.mcp_app` is mounted by `cli.py`.

Saved chats keep `calls` on the assistant message and `results` on the following empty user
message. Results are saved as sent (already cut to the size limit). Chats written without tools
load as before; calls without matching results are dropped on load, and a chat resumed without
`--tools` sends its tool messages as plain text.

## Responsive rendering

Every component implements `__rich_console__` and reads `options.max_width` at render time,
capped by `display.max_width` (default 100). Live views (`Steps`, `StreamView`, compare
lanes) re-render about 12 times per second, so resizing the window re-flows them
immediately. `Card` stacks label/value below 56 columns; `ResponsiveTable` hides
low-priority columns that don't fit. `Tail` keeps only the lines that fit on screen while an
answer streams; the full answer is printed when it finishes. `kunji compare` prints its answers
side by side (rows of up to 3) from 140 columns, ignoring `display.max_width`, and stacked below that.

## Shell mode (`kunji do`)

`shell.py` detects the shell, asks the model for a JSON proposal through `engine.stream_turn`,
and shows the confirm card. `shellrisk.py` adds local risk labels the model cannot lower.
`shellrun.execute()` is the only function that starts the command; a test checks that no other
module starts processes (besides `editor.py`, `upgrade.py` and the git calls in `prompts.py`).
See [shell-mode.md](shell-mode.md).

## Data on disk

| What | Where (see `kunji config path`) |
| --- | --- |
| Settings | `config.toml` (no secrets) |
| Usage ledger | `data/usage.jsonl` |
| Chat input history | `data/history.txt` |
| Random install id | `data/install_id` |
| Price & model caches, update check | `cache/*.json` |
| API keys | OS keychain, service name `kunji` |

Set `KUNJI_HOME` to put everything under one folder (handy for tests).

## Cloud check-in (optional, off by default)

When `cloud.url` is set, the client posts `{install_id, version, os, license_key?}` and gets
back `{payload, sig}`. The payload is trusted only if the Ed25519 signature matches a public
key in `constants.CHECKIN_PUBLIC_KEYS`, the `install_id` matches and `expires_at` is in the
future. The signed reply is cached, so it keeps working offline until it expires, and editing
the cache breaks the signature.

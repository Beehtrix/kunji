# Tool calling and MCP: design

Proposal from issue #61. Open questions were answered with the proposal defaults. Part 2 (tool loop, approval, built-in
tools, history) is implemented as described below; tool results are saved, cut to the size sent.

Design proposal for tool calling and MCP, since the issue asks for one before code. I read `providers/base.py`, `providers/openai_compat.py`, `providers/anthropic.py`, `engine.py`, `chat.py`, `attachments.py`, `config.py`, `cli.py` and `ui/components.py` at current main.

**What exists today**
- `Message` is `role` + `content: str` (+ a `meta` dict that is saved but never sent). There is nowhere to put a tool call or a tool result.
- `StreamEvent` is `text` or `usage`. Both `_parse()` methods ignore everything else in the stream, so tool deltas are dropped silently today.
- `engine.stream_turn()` is one request: it streams, prices and records one ledger row. `ChatSession._answer_with_fallback()` wraps it with the fallback chain and `budget_allows()` runs once per `send()`.
- `attachments.load()` already has the file rules I'd reuse for `read_file`: a size cap (`MAX_FILE_BYTES`), a binary check, `~`/env expansion.

**1. Streaming tool calls**

Neutral model in `providers/base.py`, so the loop doesn't care about the wire format:
```python
@dataclass
class ToolSpec:  name: str; description: str; schema: dict      # JSON Schema for arguments
@dataclass
class ToolCall:  id: str; name: str; arguments: dict
@dataclass
class ToolResult: call_id: str; content: str; is_error: bool = False
```
- `Message` gets optional `calls: list[ToolCall] | None` (assistant) and `results: list[ToolResult] | None` (a `user`-role message). `content` stays a string, so everything that touches plain chats is unchanged.
- `StreamEvent` gets `tool_call: ToolCall | None`, emitted once per call **after its arguments are complete**. Partial JSON is never exposed to the loop; the provider buffers it.
- `Provider.stream(..., tools: list[ToolSpec] | None = None)`. `None` leaves the request body byte-for-byte as today, so no existing test or provider changes behaviour.

OpenAI-compatible (`openai_compat.py`):
- Request: `tools: [{"type":"function","function":{"name","description","parameters"}}]`. Assistant messages with calls are sent as `{"role":"assistant","content":text|null,"tool_calls":[{"id","type":"function","function":{"name","arguments":"<json string>"}}]}`; results as one `{"role":"tool","tool_call_id","content"}` message each.
- Stream: `delta.tool_calls[]` entries arrive keyed by `index`; the first has `id` and `function.name`, later ones append to `function.arguments` as string fragments. Keep a dict `index -> {id, name, parts}`, and flush all of them when `finish_reason` is `tool_calls` (or `stop`/the stream ends, since some compatible servers use a different finish reason). Servers differ: some resend the whole arguments string in one chunk, some omit `id`. A missing `id` gets a generated one, and a `json.loads` failure on the final string becomes a `ToolResult(is_error=True)` telling the model its arguments were invalid JSON, not a crash.
- The existing `stream_options` retry-on-400 is kept. If a server rejects `tools` with a 400, raise a `ProviderError` with the hint "this model or server doesn't support tools" (no silent retry without tools, since the answer would be wrong).

Anthropic (`anthropic.py`):
- Request: `tools: [{"name","description","input_schema"}]`. Assistant calls are `content: [{"type":"text",...},{"type":"tool_use","id","name","input"}]`; results go in the next `user` message as `{"type":"tool_result","tool_use_id","content","is_error"}` blocks. They must come first in that message and cover every `tool_use` of the previous turn.
- Stream: `content_block_start` with `type: "tool_use"` gives `id`, `name` and the block `index`; `content_block_delta` with `delta.type == "input_json_delta"` appends `partial_json`; `content_block_stop` for that index completes the call. `message_delta.delta.stop_reason == "tool_use"` ends the step. Text blocks keep working as today.
- Usage already works per `message_start`/`message_delta`.

Tests for both: `httpx.MockTransport` with recorded-shape streams: one call, two parallel calls, arguments split mid-token, arguments in one chunk, missing `id`, invalid JSON, call after text, server error mid-stream. I'd extend the existing Hypothesis SSE test (`test_sse_property.py`) with arbitrary chunking of tool-call streams.

Providers that don't support tools (some Ollama models, some custom servers): `tools.enabled` is off by default and `kunji chat --tools` fails with a clear message if the provider rejects them. No capability table in the first PR.

**2. Safety and approval**
- Every tool call is shown before it runs: tool name, the arguments formatted readably (a path, not raw JSON; the raw JSON via "show details"), and for MCP tools the server name. The user picks:
  - **Allow once**
  - **Always allow `<tool>` this session** (only offered for read-only tools, see below)
  - **Deny** (the model gets an error result, `"The user denied this call"`, and may continue without it)
  - **Stop** (ends the loop, keeps what was gathered)
  Default is Deny. Esc, Ctrl+C and EOF mean Stop.
- Each tool declares a class: `read` (reads local files), `write`, `network`, `exec`. Built-in tools are classified by us. For MCP tools we can't trust a server's own `readOnlyHint` annotation, so **MCP tools are `unknown` and treated as write/network**: approval every time, no "always allow". A user can opt a specific MCP tool into per-session "always" with `tools.mcp.<server>.trust = ["tool_name"]` in config, a deliberate act, shown in `doctor`.
- "Always allow" is held in memory for the session only, never saved.
- Writes and network are never automatic: no flag, setting or env var enables auto-approval for them. `read` tools can be pre-approved only in a non-interactive run with an explicit `--allow-tool read_file` flag (see PR split).
- **Path rules for local tools** (these hold even if the call was approved): paths are resolved with `Path.resolve()` (symlinks followed) and must be inside `tools.roots` (default: the directory kunji was started in). Outside roots, a clear error goes to the model and no prompt is shown. Never read `.env*`, `*.pem`, `id_rsa*`, `.git/config`, or anything under `~/.ssh`, `~/.aws`, `~/.gnupg` and the kunji config and data directories (API keys and chat history), even inside the roots, unless the user adds it to `tools.allow_paths`. Size and binary limits as in `attachments.load`. Results over a cap (default 20 KB) are truncated with a visible "[truncated, N bytes]" marker.
- **Prompt injection**: a file or an MCP result can contain text that tries to steer the model. We can't solve that, so the design limits what it can do: nothing that writes or uses the network runs without a prompt that shows the real arguments, and tool results are sent as tool-result content, not as user messages. The docs will say this plainly.
- Everything shown to the user is passed through the existing `redact()` for key-like strings.
- Tool names from MCP are namespaced `server__tool` to avoid clashes with built-ins and between servers.

**3. Costs and the step limit**
- The loop lives in a new `kunji/agent.py`: `run_tool_turn(cfg, spec, model, messages, system, tools, approve, ...)`. It calls the provider once per step, so each step is a real request with its own `Usage`.
- **Each step is recorded as its own ledger row** (the same `ledger.record` path as `stream_turn`; I'd factor the record/price part of `stream_turn` into a helper both use). That keeps `kunji usage`, per-model totals and daily budgets accurate without a schema change.
- Input tokens grow each step because the full history, including tool results, is re-sent. The cost line shows a total and the step count: `3 steps · 14.2k in / 0.9k out · $0.0123`. `/cost` and `/tokens` include tool traffic.
- **Budget check before every step**, not only before the first. If the budget is reached mid-loop, the loop stops, tells the user, and keeps the gathered results in the conversation.
- **Max steps**: `tools.max_steps`, default 8, hard upper bound 25 in validation. A step is one model request. At the limit the loop asks (Continue 8 more / Stop). It is never extended silently.
- Parallel calls in one step are approved one by one, in order, and count as one step.
- A per-session cap on total tool-result bytes (default 200 KB), like `MAX_TOTAL_BYTES` for attachments.
- Fallback chain: used for step 1 only. A provider switch mid-loop would change the tool-call id format and the message shape, so a failure in step 2+ ends the loop with the error.
- Ctrl+C while the model streams ends the loop and keeps the partial text (as today). Ctrl+C while a tool runs cancels that call with an error result.
- The existing `warn_context` runs before each step.

**4. MCP: transports, SDK, config**
- **Transport first: stdio.** Servers are a command we start as a child process and talk to with JSON-RPC over stdin/stdout. It's what most MCP servers ship and needs no network code. Streamable HTTP comes later, because remote servers add auth, TLS and a real "network" safety story.
- **SDK**: the official [`mcp`](https://pypi.org/project/mcp/) Python SDK, behind an optional extra: `pip install "kunji[mcp]"`, imported lazily inside `kunji/mcp_client.py`. Without it, `kunji` behaves as today and `kunji mcp ...` prints the install command. The SDK is async (anyio) and pulls in a sizeable set of dependencies, which is the reason for the extra. I'll check the exact set before that PR.
  - Alternative: a small hand-written stdio client (initialize, `tools/list`, `tools/call`, about 150 lines, no new dependency). It's lighter but means tracking the protocol ourselves.
  - The chat loop is synchronous. The MCP client runs on one background thread with its own event loop and exposes blocking `list_tools()` / `call_tool(name, args, timeout)`. No async spreads into `chat.py`.
- **Config** (in `config.toml`):
  ```toml
  [tools]
  enabled = false          # chat --tools turns it on for a session
  max_steps = 8
  roots = ["."]
  builtin = ["read_file", "list_dir"]

  [mcp.servers.filesystem]
  command = "npx"
  args = ["-y", "@modelcontextprotocol/server-filesystem", "/home/me/project"]
  env = { LOG_LEVEL = "warn" }    # plain values only
  env_from = ["GITHUB_TOKEN"]     # copied from the current environment, never stored
  enabled = true
  ```
  `kunji mcp add/list/remove/test` mirror `providers` and `keys`. `command` is an argv list, never run through a shell. The child gets a minimal environment (PATH, HOME and the `env`/`env_from` entries), so it doesn't inherit `KUNJI_*_API_KEY`.
- **Trust**: starting an MCP server runs code on your machine. Servers load only when listed in config by the user, and the first start of a server (or any change to its `command`/`args`) asks for confirmation showing the exact command line. `kunji doctor` gets an MCP row: `filesystem  stdio  4 tools  ok` / `failed: <reason>`. A server that fails to start is skipped with a visible note and doesn't break the chat.
- Timeouts: 30 s for `initialize`, 60 s per tool call (configurable). Tool lists are fetched once per session.
- Not included: MCP resources, prompts, sampling and roots. Tools only.

**5. Chat UI**
- Tool steps render between the user message and the final answer as compact lines, using a new component next to `Steps` in `ui/components.py`:
  ```
  > read_file  src/kunji/cli.py          0.0 s   18.4 KB
  > list_dir   src/kunji/providers       0.0 s   6 entries
  > fs__search_files  "stream_turn"      0.4 s   3 results    [filesystem]
  x read_file  .env                      denied
  ```
- `/tools` lists what is active and which are "always allowed" in this session. `/tools show` prints the arguments and (truncated) results of the last turn's calls.
- The approval card uses the same `questionary` select as `home.py`. While waiting for approval the live stream view is paused so output doesn't fight the prompt.
- The toolbar shows `tools: 2` when active, and the meta line gets the step summary.
- History: assistant tool calls and results are saved with the chat, so `/resume` continues the same conversation. Old kunji versions must still read files written without tools; I'll check how `history.py` handles unknown message fields before fixing the format. Results are saved truncated to the same cap that was sent (see questions).

**Proposed split into PRs** (each is mergeable on its own; no behaviour change until PR 2)
1. **Neutral tool types and provider streaming**: `ToolSpec`/`ToolCall`/`ToolResult`, `Message.calls/results`, `StreamEvent.tool_call`, `tools=` in both providers, wire-format conversion, tests. No CLI.
2. **Tool loop and approval**: `agent.py`, ledger per step, budget and step limit, approval prompt, path rules, built-ins `read_file` and `list_dir`, `chat --tools`, `/tools`, UI lines, history, docs. The first user-visible feature.
3. **Non-interactive use**: `kunji ask --tools --allow-tool read_file`, read-only tools only. Without an explicit allow flag it refuses, since nobody can approve.
4. **MCP stdio client**: optional extra, background thread, `[mcp.servers]` config, first-start confirmation, namespacing, doctor row, MCP approval rules.
5. **`kunji mcp` management commands**: add, list, remove, test; docs for common servers.
6. **Later and separate**: HTTP transports with auth, built-in `search_files`, any write tool (it needs its own design: diff preview and an undo story).

**Out of scope for now**: write tools, shell execution (that's #52), network tools, saving "always allow" across sessions, tool use in `compare`, and provider capability tables.

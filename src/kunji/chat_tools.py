"""Tool use inside `ChatSession`: the approval prompt, the screen, `/tools`, and saving.

`chat.py` only calls into this module, so the loop itself (`agent.py`) stays free of any screen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import questionary
from prompt_toolkit.key_binding import KeyBindings, merge_key_bindings
from rich.live import Live
from rich.text import Text

from kunji.agent import (
    AgentHooks,
    AgentResult,
    ApprovalRequest,
    Decision,
    run_tool_turn,
    step_summary,
)
from kunji.catalog import fmt_money
from kunji.config import Config
from kunji.providers import Message, ProviderSpec, ToolCall, ToolResult
from kunji.tools import ToolRun, ToolSession, redact_text
from kunji.ui import Capped, StreamView, ToolStep, answer, error, get_console, hint
from kunji.ui.input import picker_style

if TYPE_CHECKING:
    from kunji.chat import ChatSession

PREVIEW_CHARS = 600


# Approval -------------------------------------------------------------------------------
def _escape_stops(question: questionary.Question) -> None:
    """Make Esc end the prompt like Ctrl+C (questionary does not bind it)."""
    bindings = KeyBindings()

    @bindings.add("escape", eager=True)
    def _(event: Any) -> None:
        event.app.exit(exception=KeyboardInterrupt)

    app = question.application
    app.key_bindings = (
        merge_key_bindings([app.key_bindings, bindings]) if app.key_bindings else bindings
    )


def select(message: str, choices: list[questionary.Choice], default: str) -> str | None:
    """Ask with a list; None for Esc, Ctrl+C or end of input."""
    question = questionary.select(
        message,
        choices=choices,
        default=default,
        style=picker_style(),
        qmark="◆",
        pointer="❯",
        instruction="(↑↓ move, enter choose, esc stop)",
        use_shortcuts=False,
    )
    _escape_stops(question)
    try:
        value = question.unsafe_ask()
    except (KeyboardInterrupt, EOFError):
        return None
    return value if isinstance(value, str) else None


def ask_approval(request: ApprovalRequest, console: Any, ask: Any = select) -> Decision:
    """Show what the model wants to run and ask. Deny is the default; Esc, Ctrl+C and end of
    input stop the loop."""
    tool = request.tool
    console.print(
        Text.assemble(("  ? ", "k.warn"), ("The model wants to run ", ""), (tool.name, "bold"))
    )
    console.print(Text(f"    {request.summary}", style="k.dim"), crop=False, overflow="fold")
    if tool.server:
        console.print(Text(f"    MCP server: {tool.server}", style="k.dim"))
    console.print(Text(f"    class: {tool.kind}", style="k.dim"))
    while True:
        choices = [questionary.Choice("Allow once", value="allow")]
        if request.can_always:
            choices.append(questionary.Choice(f"Always allow {tool.name} this session", "always"))
        choices += [
            questionary.Choice("Deny", value="deny"),
            questionary.Choice("Show details", value="details"),
            questionary.Choice("Stop", value="stop"),
        ]
        picked = ask(f"Run {tool.name}?", choices, "deny")
        if picked == "details":
            console.print(Text(request.details, style="k.dim"), crop=False, overflow="fold")
            continue
        return {
            "allow": Decision.ALLOW,
            "always": Decision.ALWAYS,
            "deny": Decision.DENY,
        }.get(picked or "", Decision.STOP)


# Turn -----------------------------------------------------------------------------------
def confirm_server(name: str, command_line: str, changed: bool, ask: Any = select) -> bool:
    """Ask before an MCP server is started. The exact command line is shown first. Anything
    but an explicit yes (Esc, Ctrl+C, end of input) means no."""
    why = "its command changed since you approved it" if changed else "it has not run before"
    out = get_console()
    out.print(Text.assemble(("  ? ", "k.warn"), (f"MCP server {name} wants to start ({why}).", "")))
    for line in command_line.splitlines():
        out.print(Text(f"    {line}", style="bold"), crop=False, overflow="fold")
    hint("    This runs a program on your computer, with your permissions.")
    picked = ask(
        f"Start {name}?",
        [questionary.Choice("No", value="no"), questionary.Choice("Yes, start it", value="yes")],
        "no",
    )
    return bool(picked == "yes")


def start(cfg: Config) -> ToolSession:
    session = ToolSession.from_config(cfg)
    if cfg.get("mcp.servers"):
        from kunji import mcp_tools

        mcp_tools.attach(session, cfg, confirm_server, lambda text: hint(f"  {text}"))
    return session


def run_turn(
    chat: ChatSession, spec: ProviderSpec, model: str, first_view: StreamView
) -> AgentResult:
    """Answer the last message with the tool loop, drawing each step as it happens."""
    session = chat.tool_session
    assert session is not None
    console = chat.console
    live: list[Live] = []
    current: list[StreamView] = []
    later: list[int] = []  # filled once the first request is over

    def started(step: int) -> None:
        view = StreamView(motion=chat.cfg.motion)
        current[:] = [view]
        live[:] = [Live(view, console=console, refresh_per_second=12, transient=True)]
        live[0].start()

    def ended(step: int) -> None:
        for item in live:
            item.stop()
        live.clear()

    def on_text(text: str) -> None:
        if current:
            current[0].text += text
        if not later:  # the first request decides whether a fallback is allowed
            first_view.text += text

    def step_text(text: str) -> None:
        later.append(1)
        console.print(Capped(answer(text)))

    def on_run(run: ToolRun) -> None:
        later.append(1)
        console.print(
            Capped(ToolStep(run.name, run.summary, run.status, run.elapsed, run.note, run.server))
        )

    hooks = AgentHooks(
        budget_ok=chat.budget_allows,
        before_step=chat.warn_context,
        on_text=on_text,
        stream_started=started,
        stream_ended=ended,
        on_step_text=step_text,
        on_run=on_run,
        confirm_more=lambda n: confirm_more(n),
    )
    result = run_tool_turn(
        chat.cfg,
        spec,
        model,
        chat.messages,
        chat.system,
        session,
        lambda request: ask_approval(request, console),
        hooks,
        catalog=chat.catalog,
    )
    if result.error is not None:
        error(result.error.message, result.error.hint)
    return result


def confirm_more(steps: int, ask: Any = select) -> bool:
    picked = ask(
        f"The model has used {steps} steps. Keep going?",
        [
            questionary.Choice(f"Continue {steps} more", value="more"),
            questionary.Choice("Stop", value="stop"),
        ],
        "stop",
    )
    return bool(picked == "more")


def meta_line(result: AgentResult, cfg: Config) -> Text:
    parts = [
        result.model,
        step_summary(result, fmt_money(cfg, result.cost_usd)),
        f"{result.elapsed:.1f}s",
    ]
    if result.interrupted:
        parts.append("stopped")
    return Text("  " + " · ".join(parts), style="k.dim")


def toolbar_text(chat: ChatSession) -> str:
    return f"tools: {len(chat.tool_session.tools)}" if chat.tool_session else ""


# Messages: saving, loading, and plain chats -------------------------------------------
def last_question(messages: list[Message]) -> int | None:
    """Index of the last message the user typed (not a tool-result message)."""
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].role == "user" and messages[i].results is None:
            return i
    return None


def saved_fields(message: Message) -> dict[str, Any]:
    """The tool parts of a message, for the chat file. Empty for a plain message."""
    out: dict[str, Any] = {}
    if message.calls:
        out["calls"] = [
            {
                "id": c.id,
                "name": c.name,
                "arguments": c.arguments,
                **({"error": c.error} if c.error else {}),
            }
            for c in message.calls
        ]
    if message.results is not None:
        out["results"] = [
            {
                "call_id": r.call_id,
                "content": r.content,
                **({"is_error": True} if r.is_error else {}),
            }
            for r in message.results
        ]
    return out


def _calls_from(saved: object) -> list[ToolCall] | None:
    if not isinstance(saved, list):
        return None
    calls = []
    for item in saved:
        if not (isinstance(item, dict) and isinstance(item.get("id"), str)):
            return None
        args = item.get("arguments")
        error = item.get("error")
        calls.append(
            ToolCall(
                item["id"],
                str(item.get("name", "")),
                args if isinstance(args, dict) else {},
                error if isinstance(error, str) else None,
            )
        )
    return calls or None


def _results_from(saved: object) -> list[ToolResult] | None:
    if not isinstance(saved, list):
        return None
    results = []
    for item in saved:
        if not (isinstance(item, dict) and isinstance(item.get("call_id"), str)):
            return None
        results.append(
            ToolResult(item["call_id"], str(item.get("content", "")), item.get("is_error") is True)
        )
    return results


def load_message(saved: dict[str, Any], images: list[Any]) -> Message | None:
    """A Message from a saved one, or None to skip it. Chats saved without tools load as before;
    malformed tool fields are ignored rather than failing the resume."""
    if saved.get("role") not in ("user", "assistant"):
        return None
    calls = _calls_from(saved.get("calls")) if saved["role"] == "assistant" else None
    results = _results_from(saved.get("results")) if saved["role"] == "user" else None
    if not (saved.get("content") or images or calls or results):
        return None
    return Message(
        saved["role"],
        saved.get("content", ""),
        saved.get("meta"),
        images,
        calls=calls,
        results=results,
    )


def repair(messages: list[Message]) -> list[Message]:
    """Drop tool calls that have no results (and results with no calls) so a provider never
    sees a half-finished exchange, e.g. from a hand-edited or cut-off chat file."""
    out: list[Message] = []
    i = 0
    while i < len(messages):
        m = messages[i]
        nxt = messages[i + 1] if i + 1 < len(messages) else None
        if m.calls:
            ids = {c.id for c in m.calls}
            answered = {r.call_id for r in (nxt.results or [])} if nxt is not None else set()
            if nxt is not None and nxt.results is not None and ids <= answered:
                out += [m, nxt]
                i += 2
                continue
            m = Message(m.role, m.content, m.meta, m.images)
            if not m.content:
                i += 1
                continue
        elif m.results is not None:
            i += 1  # results with no calls before them
            continue
        out.append(m)
        i += 1
    return out


def plain(messages: list[Message], session: ToolSession | None) -> list[Message]:
    """The messages to send. With tools off, saved tool calls and results become plain text,
    since providers refuse tool blocks in a request that defines no tools."""
    if session is not None or not any(m.calls or m.results is not None for m in messages):
        return messages
    out = []
    for m in messages:
        if m.calls:
            notes = [f"[Called {c.name} {redact_text(str(c.arguments))}]" for c in m.calls]
            out.append(Message(m.role, "\n".join([m.content, *notes]).strip(), m.meta, m.images))
        elif m.results is not None:
            blocks = [
                f"[Tool result{' (error)' if r.is_error else ''}]\n{r.content}" for r in m.results
            ]
            out.append(Message("user", "\n\n".join(blocks)))
        else:
            out.append(m)
    return out


# /tools ---------------------------------------------------------------------------------
def command(chat: ChatSession, arg: str) -> None:
    session = chat.tool_session
    console = chat.console
    if session is None:
        hint("  Tools are off. Start a chat with: kunji chat --tools")
        hint("  Or turn them on for every chat: kunji config set tools.enabled true")
        return
    if arg.strip() == "show":
        show_last(chat, session)
        return
    if arg.strip():
        hint("  Usage: /tools   or   /tools show")
        return
    for tool in session.tools.values():
        allowed = "always allowed this session" if session.is_always(tool) else "asks each time"
        console.print(
            Text.assemble(
                ("  ", ""),
                (tool.name, "bold"),
                (f"  {tool.kind}, {allowed}", "k.dim"),
                (f"  [{tool.server}]" if tool.server else "", "k.dim"),
            )
        )
    roots = ", ".join(str(p) for p in session.ctx.roots)
    hint(f"  Folders the tools may read: {roots}")
    hint(f"  Up to {session.max_steps} model steps per message. Nothing runs until you approve it.")


def show_last(chat: ChatSession, session: ToolSession) -> None:
    if not session.last_runs:
        hint("  No tool calls in the last turn.")
        return
    for run in session.last_runs:
        chat.console.print(
            Capped(ToolStep(run.name, run.summary, run.status, run.elapsed, run.note, run.server))
        )
        args = redact_text(str(run.arguments), session.secrets)
        chat.console.print(
            Text(f"    arguments: {args}", style="k.dim"), crop=False, overflow="fold"
        )
        body = run.content
        if len(body) > PREVIEW_CHARS:
            body = body[:PREVIEW_CHARS] + f"… [{len(run.content) - PREVIEW_CHARS} more characters]"
        chat.console.print(Text(f"    result: {body}", style="k.dim"), crop=False, overflow="fold")

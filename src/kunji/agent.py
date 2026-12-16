"""The tool loop: ask the model, run the tools it calls (only after the user approves), repeat.

One step is one provider request. Every step gets its own ledger row, and the budget is checked
before every step. The loop is plain and synchronous; `chat_tools` supplies the screen and the
prompts.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum

import httpx

from kunji.catalog import Catalog
from kunji.config import Config
from kunji.engine import TurnResult, _no_vision, record_usage, settle_usage
from kunji.keystore import redact
from kunji.providers import (
    Message,
    ProviderError,
    ProviderSpec,
    ToolCall,
    ToolResult,
    Usage,
    make_provider,
)
from kunji.tools import (
    MAX_ERROR_CHARS,
    Tool,
    ToolError,
    ToolRun,
    ToolSession,
    describe_call,
    details_of,
    redact_text,
)


class Decision(Enum):
    ALLOW = "allow"  # this call only
    ALWAYS = "always"  # this tool, for this session (read tools only)
    DENY = "deny"
    STOP = "stop"


@dataclass
class ApprovalRequest:
    tool: Tool
    call: ToolCall
    summary: str  # readable arguments, secrets masked
    details: str  # the arguments as JSON, secrets masked
    can_always: bool


Approve = Callable[[ApprovalRequest], Decision]

DENIED_TEXT = "The user denied this call"
STOPPED_TEXT = "Not run: the user stopped the tool loop."

# Shown as the answer when the loop ends without the model saying anything more.
END_NOTES = {
    "user": "(Tool use stopped. The results gathered so far are kept in this chat.)",
    "budget": "(Stopped: the daily budget was reached. The results so far are kept in this chat.)",
    "limit": "(Stopped at the step limit. The results so far are kept in this chat.)",
    "error": "(The provider failed mid-way. The results so far are kept in this chat.)",
    "empty": "(The model sent no text after the tools. The results so far are kept in this chat.)",
    "interrupted": "(Stopped. The results so far are kept in this chat.)",
}


@dataclass
class AgentHooks:
    """Everything the loop needs from the screen. All optional, so tests can use just a few."""

    budget_ok: Callable[[ProviderSpec], bool] | None = None
    before_step: Callable[[ProviderSpec, str], None] | None = None
    on_text: Callable[[str], None] | None = None
    stream_started: Callable[[int], None] | None = None  # step number
    stream_ended: Callable[[int], None] | None = None
    on_step_text: Callable[[str], None] | None = None  # text that came with tool calls
    on_run: Callable[[ToolRun], None] | None = None
    confirm_more: Callable[[int], bool] | None = None  # at the step limit: continue?


@dataclass
class AgentResult(TurnResult):
    steps: int = 1
    last_usage: Usage | None = None  # the final request: what the next one will start from
    runs: list[ToolRun] = field(default_factory=list)
    stopped: str = ""  # "", "user", "budget", "limit", "error" or "interrupted"
    error: ProviderError | None = None
    step_costs: list[float | None] = field(default_factory=list)


def _add(total: Usage, step: Usage) -> Usage:
    return Usage(
        total.input_tokens + step.input_tokens,
        total.output_tokens + step.output_tokens,
        total.estimated or step.estimated,
        total.cached_tokens + step.cached_tokens,
        total.cache_write_tokens + step.cache_write_tokens,
        total.reasoning_tokens + step.reasoning_tokens,
    )


def run_tool_turn(
    cfg: Config,
    spec: ProviderSpec,
    model: str,
    messages: list[Message],
    system: str,
    session: ToolSession,
    approve: Approve,
    hooks: AgentHooks | None = None,
    catalog: Catalog | None = None,
    transport: httpx.BaseTransport | None = None,
    record: bool = True,
) -> AgentResult:
    """Run model steps until the model answers without tool calls, or something stops it.

    Tool-call and tool-result messages are appended to `messages` as they happen, so a loop that
    ends early still leaves a valid conversation. A failure of the first request is raised (the
    caller may try a fallback model); a failure of a later one ends the loop and is returned in
    `error`, because switching models mid-loop would change the tool-call format.
    """
    hooks = hooks or AgentHooks()
    catalog = catalog or Catalog(cfg)
    if any(m.sent_images() for m in messages) and (
        catalog.supports_images(spec.id, model, spec.openrouter_prefix) is False
    ):
        raise _no_vision(spec, model)
    max_tokens = int(cfg.get("chat.max_tokens", 4096) or 4096)
    started = time.monotonic()
    session.last_runs = []
    tools = session.specs()
    total = Usage()
    last_usage: Usage | None = None
    costs: list[float | None] = []
    steps = 0
    allowed = session.max_steps
    stopped = ""
    error: ProviderError | None = None
    text = ""
    interrupted = False
    added = 0  # messages this turn put into `messages`
    with make_provider(spec, transport=transport, cfg=cfg) as provider:
        if provider.api_key:
            session.secrets.add(provider.api_key)
        while True:
            if steps >= allowed:
                if hooks.confirm_more is not None and hooks.confirm_more(session.max_steps):
                    allowed += session.max_steps
                else:
                    stopped = "limit"
                    break
            if hooks.budget_ok is not None and not hooks.budget_ok(spec):
                stopped = "budget"
                break
            if hooks.before_step is not None:
                hooks.before_step(spec, model)
            number = steps + 1
            parts: list[str] = []
            calls: list[ToolCall] = []
            usage: Usage | None = None
            step_started = time.monotonic()
            if hooks.stream_started:
                hooks.stream_started(number)
            try:
                for event in provider.stream(
                    model, messages, system=system, max_tokens=max_tokens, tools=tools
                ):
                    if event.text:
                        parts.append(event.text)
                        if hooks.on_text:
                            hooks.on_text(event.text)
                    if event.tool_call:
                        calls.append(event.tool_call)
                    if event.usage:
                        usage = event.usage
            except ProviderError as exc:
                if number == 1:
                    raise
                error, stopped = exc, "error"
                break
            except KeyboardInterrupt:
                interrupted = True
                calls = []  # a call cut short is never run
            finally:
                if hooks.stream_ended:
                    hooks.stream_ended(number)
            steps = number
            text = "".join(parts)
            step_usage, step_cost = settle_usage(
                catalog, spec, model, usage, text, system, messages
            )
            if record and (text or calls or step_usage.input_tokens):
                record_usage(spec, model, step_usage, step_cost)
            total = _add(total, step_usage)
            last_usage = step_usage
            costs.append(step_cost)
            if interrupted:
                stopped = "interrupted"
                break
            if not calls:
                break
            meta = {
                "model": f"{spec.id}:{model}",
                "input_tokens": step_usage.input_tokens,
                "output_tokens": step_usage.output_tokens,
                "cost_usd": step_cost,
                "elapsed": round(time.monotonic() - step_started, 2),
            }
            messages.append(Message("assistant", text, meta, calls=calls))
            if text and hooks.on_step_text:
                hooks.on_step_text(text)
            results, stop = _run_calls(calls, session, approve, hooks)
            messages.append(Message("user", "", results=results))
            added += 2
            text = ""
            if stop:
                stopped = "user"
                break
    if not text and added and not stopped and not interrupted:
        stopped = "empty"  # no visible text after the tools; keep the exchange anyway
    if not text and added and stopped:
        text = END_NOTES.get(stopped, "")
    cost = None if any(c is None for c in costs) else sum(c for c in costs if c is not None)
    return AgentResult(
        spec,
        model,
        text,
        total,
        cost,
        time.monotonic() - started,
        interrupted,
        steps=max(steps, 1),
        last_usage=last_usage,
        runs=list(session.last_runs),
        stopped=stopped,
        error=error,
        step_costs=costs,
    )


def _run_calls(
    calls: list[ToolCall], session: ToolSession, approve: Approve, hooks: AgentHooks
) -> tuple[list[ToolResult], bool]:
    """Answer every call of one step, in order. Returns the results and whether the user
    chose Stop (the calls after it are answered as not run, so the model's message stays valid)."""
    results: list[ToolResult] = []
    stop = False
    for call in calls:
        tool = session.tools.get(call.name)
        summary = describe_call(tool, call.name, call.arguments, session.secrets)
        run = ToolRun(
            call.name,
            summary,
            "error",
            arguments=call.arguments,
            server=tool.server if tool else "",
        )
        result = _one_call(call, tool, run, session, approve, stop)
        if run.status == "stopped":
            stop = True
        results.append(result)
        run.content = redact(result.content, *session.secrets)
        session.last_runs.append(run)
        if hooks.on_run:
            hooks.on_run(run)
    return results, stop


def _one_call(
    call: ToolCall,
    tool: Tool | None,
    run: ToolRun,
    session: ToolSession,
    approve: Approve,
    stopping: bool,
) -> ToolResult:
    def fail(text: str, status: str, note: str = "") -> ToolResult:
        run.status, run.note = status, note
        # Error text can echo a key too (a server's error, a bad argument): mask it like results.
        # Mask first, then cut, so a secret that straddles the cut leaves no fragment.
        masked = redact_text(text, session.secrets)[:MAX_ERROR_CHARS]
        return ToolResult(call.id, masked, is_error=True)

    if stopping:
        return fail(STOPPED_TEXT, "stopped", "not run")
    if call.error:
        return fail(call.error, "rejected", "bad arguments")
    if tool is None:
        names = ", ".join(session.tools) or "none"
        return fail(f"Unknown tool {call.name!r}. Available tools: {names}.", "rejected", "unknown")
    try:
        tool.check(call.arguments, session.ctx)  # path rules: refused without asking
    except ToolError as exc:
        return fail(str(exc), "rejected", "refused")
    except Exception as exc:  # a check bug must not end the chat
        return fail(f"The call could not be checked ({type(exc).__name__}).", "rejected", "refused")
    if not session.is_always(tool):
        request = ApprovalRequest(
            tool,
            call,
            run.summary,
            details_of(call.arguments, session.secrets),
            tool.can_always_allow,
        )
        try:
            decision = approve(request)
        except (KeyboardInterrupt, EOFError):
            decision = Decision.STOP
        if decision is Decision.STOP:
            return fail(STOPPED_TEXT, "stopped", "stopped")
        if decision is Decision.ALWAYS:
            session.allow_always(tool)
        elif decision is not Decision.ALLOW:
            return fail(DENIED_TEXT, "denied", "denied")
    started = time.monotonic()
    try:
        # Mask first, then cut: a secret that straddles the cut must not leave a fragment.
        content = session.fit_result(
            redact_text(tool.run(call.arguments, session.ctx), session.secrets)
        )
    except ToolError as exc:
        run.elapsed = time.monotonic() - started
        return fail(str(exc), "error")
    except KeyboardInterrupt:
        run.elapsed = time.monotonic() - started
        return fail("Cancelled by the user.", "error", "cancelled")
    except Exception as exc:  # a tool bug must not end the chat
        run.elapsed = time.monotonic() - started
        return fail(f"The tool failed ({type(exc).__name__}).", "error")
    run.elapsed = time.monotonic() - started
    run.status, run.note = "ok", tool.note(content)
    return ToolResult(call.id, content)


def _k(count: int) -> str:
    return f"{count / 1000:.1f}k" if count >= 1000 else str(count)


def step_summary(result: AgentResult, money: str) -> str:
    """'3 steps · 14.2k in / 0.9k out · $0.0123'"""
    usage = result.usage
    approx = "~" if usage.estimated else ""
    return (
        f"{result.steps} step{'' if result.steps == 1 else 's'} · "
        f"{approx}{_k(usage.input_tokens)} in / {approx}{_k(usage.output_tokens)} out · {money}"
    )

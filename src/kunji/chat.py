"""Interactive chat session."""

from __future__ import annotations

import copy
import json
import math
import os
import shutil
import time
from datetime import datetime
from pathlib import Path

import pyperclip
import questionary
from rich.cells import cell_len
from rich.text import Text

from kunji import (
    attachments,
    chat_tools,
    checkin,
    editor,
    history,
    history_index,
    prompts,
    secret_scan,
    upgrade,
    usage,
)
from kunji import project as project_files
from kunji.agent import AgentResult
from kunji.catalog import Catalog, fmt_money, refresh_in_background
from kunji.config import Config, cache_dir, data_dir, ensure_dir
from kunji.constants import MAX_TOKENS
from kunji.engine import RunCap, TurnResult, fallback_chain, stream_turn
from kunji.errors import budget_card, show_provider_error
from kunji.i18n import t
from kunji.providers import (
    ImagePart,
    Message,
    ProviderError,
    ProviderSpec,
    make_provider,
    resolve_ref,
)
from kunji.providers.base import IMAGE_TOKEN_ESTIMATE, REASONING_LEVELS, estimate_tokens
from kunji.providers.registry import all_specs, key_for
from kunji.ui import (
    Capped,
    Column,
    ResponsiveTable,
    Steps,
    StreamView,
    Strip,
    answer,
    code_blocks,
    error,
    get_console,
    get_err_console,
    hint,
    keys_line,
    status_text,
    stream_live,
    success,
    thought_summary,
    warn,
)
from kunji.ui.input import (
    PROMPT_MESSAGE,
    SLASH_COMMANDS,
    PaletteRequested,
    chat_prompt,
    pick,
)
from kunji.ui.palette import collect_items, open_palette


def budget_allows(cfg: Config, spec: ProviderSpec, warned: set[str]) -> bool:
    """False (after saying why) when today's budget for `spec` is used up. Warns once per scope
    at 80%; `warned` remembers the scopes already warned about."""
    status = usage.check_budget(cfg, spec.id)
    limit = fmt_money(cfg, None, display_amount=status.limit)
    spent = fmt_money(cfg, None, display_amount=status.spent)
    scope = "all providers" if status.scope == "all" else spec.name
    if status.state == "block":
        get_err_console().print(budget_card(scope, spent, limit, status.scope))
        return False
    if status.state == "warn" and status.scope not in warned:
        warned.add(status.scope)
        warn(f"80% of today's budget used for {scope}: {spent} / {limit}")
    return True


def meta_line(result: TurnResult, cfg: Config) -> Text:
    if isinstance(result, AgentResult) and result.steps > 1:
        return chat_tools.meta_line(result, cfg)
    approx = "~" if result.usage.estimated else ""
    parts = [
        result.model,
        f"{approx}{result.usage.input_tokens:,} in",
        f"{approx}{result.usage.output_tokens:,} out",
        fmt_money(cfg, result.cost_usd),
        f"{result.elapsed:.1f}s",
    ]
    if result.usage.cached_tokens > 0 and not result.usage.estimated:
        parts[1] += " " + t("chat.meta.cached", count=f"{result.usage.cached_tokens:,}")
    if result.saved_usd:
        parts.insert(2, t("chat.meta.saved", amount=fmt_money(cfg, result.saved_usd)))
    if result.interrupted:
        parts.append("stopped")
    return Text("  " + " · ".join(parts), style="k.dim")


def answer_meta(result: TurnResult) -> dict:
    """What is saved with an answer. Cost is in USD, as in the usage ledger."""
    meta: dict = {
        "model": result.ref,
        "input_tokens": result.usage.input_tokens,
        "output_tokens": result.usage.output_tokens,
        "cost_usd": result.cost_usd,
        "elapsed": round(result.elapsed, 2),
    }
    if result.usage.estimated:
        meta["estimated"] = True
    if result.interrupted:
        meta["interrupted"] = True
    return meta


CONTEXT_WARN_AT = 0.75


def saved_images(saved: dict) -> list[ImagePart]:
    """Image references of a saved message (no data). Missing or malformed ones are skipped."""
    refs = saved.get("images")
    if not isinstance(refs, list):
        return []
    return [part for part in map(ImagePart.from_ref, refs) if part is not None]


def thinking_tokens(result: TurnResult) -> int:
    """Tokens spent on reasoning: the provider's count, else a guess from the text received."""
    return result.usage.reasoning_tokens or estimate_tokens(result.thinking)


def fmt_tokens(count: int) -> str:
    """Rounded token count for messages: 110000 -> '110k', 1048576 -> '1M'."""
    count = max(0, min(count, MAX_TOKENS))  # integer maths only: huge values must not raise
    if count >= 999_500:  # the point where "k" would round up to 1000k
        tenths = (count + 50_000) // 100_000
        whole, frac = divmod(tenths, 10)
        return f"{whole}.{frac}M" if frac else f"{whole}M"
    if count >= 1000:
        return f"{(count + 500) // 1000}k"
    return str(count)


def cached_models(provider_id: str) -> list[str]:
    try:
        return json.loads((cache_dir() / f"models_{provider_id}.json").read_text("utf-8"))
    except (OSError, ValueError):
        return []


def save_models_cache(provider_id: str, models: list[str]) -> None:
    from kunji.config import atomic_write

    try:
        atomic_write(cache_dir() / f"models_{provider_id}.json", json.dumps(models).encode())
    except OSError:
        pass


def configured_refs(cfg: Config) -> list[str]:
    refs: list[str] = []
    aliases = cfg.get("aliases")
    if isinstance(aliases, dict):
        refs += [name for name in aliases if isinstance(name, str) and name not in all_specs(cfg)]
    for pid in all_specs(cfg):
        entry = cfg.provider_entry(pid)
        if entry.get("default_model"):
            refs.append(f"{pid}:{entry['default_model']}")
        refs += [f"{pid}:{m}" for m in cached_models(pid)[:200]]
    return list(dict.fromkeys(refs))


def _shorten_middle(text: str, room: int) -> str:
    """Fit text into `room` cells by replacing the middle with an ellipsis."""
    if cell_len(text) <= room:
        return text
    room = max(room, 3)
    head = room // 2
    tail = room - 1 - head
    return text[:head] + "…" + (text[len(text) - tail :] if tail else "")


TOOLBAR_CLASS = "class:bottom-toolbar.text"
BAR_CELLS = 10
_BAR_CLASS = {"ok": "class:bar-ok", "warn": "class:bar-warn", "block": "class:bar-error"}


def _no_color() -> bool:
    return bool(os.environ.get("NO_COLOR"))  # https://no-color.org: set and not empty


def _fragments_text(fragments: list[tuple[str, str]]) -> str:
    return "".join(text for _, text in fragments)


def _join_fragments(parts: list[list[tuple[str, str]]]) -> list[tuple[str, str]]:
    """Leading space, then the parts separated by `  ·  `, as one list of fragments."""
    out: list[tuple[str, str]] = [(TOOLBAR_CLASS, " ")]
    for i, part in enumerate(parts):
        if i:
            out.append((TOOLBAR_CLASS, "  ·  "))
        out.extend(part)
    return out


def _budget_ratio(status: usage.BudgetStatus) -> float:
    return status.spent / status.limit if status.limit > 0 else 0.0


def _toolbar_budget(cfg: Config, provider: str) -> usage.BudgetStatus:
    """The budget closest to its limit; on a tie of ratios the stricter state wins."""
    order = {"ok": 1, "warn": 2, "block": 3}
    statuses = usage.budget_statuses(cfg, provider)
    if not statuses:
        return usage.BudgetStatus("none")

    def key(s: usage.BudgetStatus) -> tuple[float, int]:
        r = _budget_ratio(s)
        return (r if math.isfinite(r) else math.inf, order[s.state])

    return max(statuses, key=key)


def _budget_bar(status: usage.BudgetStatus, limit_text: str) -> list[tuple[str, str]]:
    """`▰▰▰▱▱▱▱▱▱▱ 19% of $2.00`: accent below 80%, warn from 80%, error at 100%."""
    ratio = _budget_ratio(status)
    full = status.state == "block"
    # Any spend shows at least one cell; the bar is only full once the budget is used up.
    filled = BAR_CELLS if full else min(BAR_CELLS - 1, math.ceil(ratio * BAR_CELLS))
    percent = int(ratio * 100)  # rounds down so 99.9% never reads as 100%
    if full:
        percent = max(percent, 100)
    cls = _BAR_CLASS.get(status.state, _BAR_CLASS["ok"])
    return [
        (cls, "\u25b0" * filled),
        ("class:bar-empty", "\u25b1" * (BAR_CELLS - filled)),
        (TOOLBAR_CLASS, " "),
        (cls, f"{percent}%"),
        (TOOLBAR_CLASS, f" of {limit_text}"),
    ]


def _budget_percent(status: usage.BudgetStatus) -> tuple[str, str]:
    """Style class and text of the percentage alone, e.g. `85%`."""
    ratio = _budget_ratio(status)
    cls = _BAR_CLASS.get(status.state, _BAR_CLASS["ok"])
    ratio = _budget_ratio(status)
    if not math.isfinite(ratio):
        return cls, "?"
    percent = max(int(ratio * 100), 100) if status.state == "block" else int(ratio * 100)
    return cls, f"{percent}%"


def questionary_choice(title: str, value: str) -> questionary.Choice:
    return questionary.Choice(title, value=value)


CONTEXT_WARN_PERCENT = 75
CONTEXT_ERROR_AT = 90  # percent
CONTEXT_METER_FULL_WIDTH = 60  # narrower terminals show only the percentage


def _context_meter(
    tokens: int, limit: int, full: bool, no_color: bool = False
) -> list[tuple[str, str]]:
    """`ctx 38%` (or just `38%` when `full` is false): amber from 75%, red from 90%."""
    percent_value = tokens * 100 // limit  # integer maths: 580 of 1000 is 58%, never 57.99...
    cls = "class:bar-ok"
    if percent_value >= CONTEXT_ERROR_AT:
        cls = "class:bar-error"
    elif percent_value >= CONTEXT_WARN_PERCENT:
        cls = "class:bar-warn"
    percent = f"{percent_value}%"  # rounds down so 74.9% never reads as 75%
    if no_color:
        cls = TOOLBAR_CLASS
    if not full:
        return [(cls, percent)]
    return [(TOOLBAR_CLASS, t("chat.ctx") + " "), (cls, percent)]


class ChatSession:
    def __init__(
        self,
        cfg: Config,
        model_ref: str | None = None,
        system: str | None = None,
        resume: history.ChatRecord | None = None,
        from_menu: bool = False,
        no_history: bool = False,
        tools: bool = False,
        cap: RunCap | None = None,
        system_source: str | None = None,
        project: project_files.Project | None = None,
    ):
        self.cfg = cfg
        self.cap = cap
        self.project = project
        self.from_menu = from_menu
        self.console = get_console()
        self.spec, self.model = resolve_ref(cfg, model_ref or (resume.model if resume else None))
        if system is None:
            system = resume.system if resume else str(cfg.get("chat.system_prompt") or "")
        self.system = system
        self.system_source = system_source if system else None
        self.record = resume
        self.resumed = resume is not None
        self.messages: list[Message] = chat_tools.repair(
            [
                msg
                for m in (resume.messages if resume else [])
                if (msg := chat_tools.load_message(m, saved_images(m)))
            ]
        )
        self.tool_session = (
            chat_tools.start(cfg) if tools or cfg.get("tools.enabled") is True else None
        )
        self.pending: list[attachments.Attachment] = []
        self.no_history = no_history
        self.save_history = not no_history and bool(cfg.get("chat.history", True))
        self.reasoning = str(cfg.get("chat.reasoning", "off"))  # /think changes it for this chat
        self.session_cost = 0.0
        self.unpriced = 0
        self.turns = 0
        self.warned_budget: set[str] = set()
        self.warned_context: set[str] = set()
        # (original message, edited text) from a failed /edit resend; the next /edit on that message
        # reopens it. Cleared on /new.
        self.edit_draft: tuple[Message, str] | None = None
        # Real size of the conversation after the last answer, and how many messages it covered.
        self.known_tokens: int | None = None
        self.known_messages = 0
        self.known_ref: str | None = None  # the model that reported known_tokens
        refresh_in_background(cfg)
        checkin.check_updates_in_background(cfg)
        self.catalog = Catalog(cfg)

    # UI pieces ---------------------------------------------------------------
    @property
    def ref(self) -> str:
        return f"{self.spec.id}:{self.model}"

    def toolbar(self, width: int | None = None) -> list[tuple[str, str]]:
        """Styled fragments for prompt_toolkit's bottom toolbar, fitted to `width` columns.

        The context meter (`ctx 38%`, only the percentage under 60 columns) follows the model.
        Dropped in this order as the terminal narrows: /help, then the bar (replaced by plain
        `today $x / $y`), then that text (replaced by just the percentage), then the percentage.
        Pending files outrank the budget because they are short and tell you what the next
        message will send. The model stays; if it still does not fit it is shortened in the middle.
        """
        status = _toolbar_budget(self.cfg, self.spec.id)
        if status.state == "none":
            text = f"today {fmt_money(self.cfg, usage.spent_today_usd())}"
            bar: list[tuple[str, str]] = [(TOOLBAR_CLASS, text)]
            plain = compact = bar
        else:
            limit = fmt_money(self.cfg, None, display_amount=status.limit)
            spent = fmt_money(self.cfg, None, display_amount=status.spent)
            plain = [(TOOLBAR_CLASS, f"today {spent} / {limit}")]
            bar = (
                plain
                if _no_color() or not math.isfinite(_budget_ratio(status))
                else _budget_bar(status, limit)
            )
            cls, pct = _budget_percent(status)
            compact = [(TOOLBAR_CLASS if _no_color() else cls, pct)]
        files = ""
        if self.pending:
            n = len(self.pending)
            files = f"\U0001f4ce {n} file{'' if n == 1 else 's'}"
            pics = len(attachments.images_of(self.pending))
            if pics:
                files += f" ({pics} image{'' if pics == 1 else 's'})"
        if tools_text := chat_tools.toolbar_text(self):
            files = f"{files}  {tools_text}" if files else tools_text
        if width is None:
            width = shutil.get_terminal_size().columns
        help_part = [(TOOLBAR_CLASS, "/help")]
        ref = self.ref
        meter = self._toolbar_context(width)
        # (budget part, show /help, show the context meter) from most to least detail.
        for budget, show_help, show_ctx in (
            (bar, True, True),
            (bar, False, True),
            (plain, False, True),
            (compact, False, True),
            (None, False, True),
            (None, False, False),
        ):
            parts = [[(TOOLBAR_CLASS, ref)]]
            if meter and show_ctx:
                parts.append(meter)
            if budget:
                parts.append(budget)
            if files:
                parts.append([(TOOLBAR_CLASS, files)])
            if show_help:
                parts.append(help_part)
            line = _join_fragments(parts)
            if cell_len(_fragments_text(line)) <= width:
                return line
        # Still too wide with everything optional dropped: shorten the model name in the middle,
        # keeping the provider prefix and the end of the model id.
        room = width - (cell_len(_fragments_text(line)) - cell_len(ref))
        return [(c, _shorten_middle(ref, room) if t == ref else t) for c, t in line]

    def _toolbar_context(self, width: int) -> list[tuple[str, str]] | None:
        """The context-window meter, or None while the model's limit is unknown."""
        limit = self.catalog.context_for(self.spec.id, self.model, self.spec.openrouter_prefix)
        if not limit:
            return None
        return _context_meter(
            self.conversation_tokens(), limit, width >= CONTEXT_METER_FULL_WIDTH, _no_color()
        )

    def toolbar_text(self, width: int | None = None) -> str:
        return _fragments_text(self.toolbar(width))

    def header(self) -> None:
        _, source = key_for(self.spec)
        status = usage.check_budget(self.cfg, self.spec.id)
        rows = [
            ("Provider", self.spec.name, 2),
            ("Model", self.model, 0),
            (
                "Key",
                t("vertex.login")
                if self.spec.kind == "vertex"
                else "local"
                if not self.spec.needs_key
                else ("keychain" if source == "keychain" else source.replace("env:", "")),
                4,
            ),
            ("Today", fmt_money(self.cfg, usage.spent_today_usd()), 3),
            ("State", status_text("READY"), 1),
        ]
        if status.state != "none":
            rows.insert(
                4,
                (
                    "Budget",
                    f"{fmt_money(self.cfg, None, display_amount=status.spent)}"
                    f" / {fmt_money(self.cfg, None, display_amount=status.limit)}",
                    3,
                ),
            )
        self.console.print(Strip(rows, title="kunji chat"))
        if not self.from_menu:
            from kunji.upgrade import notice

            line = notice(self.cfg)
            if line:
                self.console.print(Capped(line))
        if self.project:
            hint("  " + project_files.describe(self.project))
        if self.no_history:
            hint("  This chat won't be saved (--no-history).")
        if self.resumed and self.record:
            n = self.record.turns
            hint(
                f"  Resumed chat {self.record.id}: {self.record.title}  "
                f"({n} earlier message{'s' if n != 1 else ''})"
            )
            earlier = sum(len(m.images) for m in self.messages)
            if earlier:
                hint(
                    f"  {earlier} image{'' if earlier == 1 else 's'} in this chat "
                    "won't be sent again (only the file name and size are saved). "
                    "Attach it again with /file if the model needs to see it."
                )
            last = next((m for m in reversed(self.messages) if m.role == "assistant"), None)
            if last:
                import re

                plain = re.sub(r"```[\s\S]*?```", " [code] ", last.content)
                plain = re.sub(r"[*_`#>]+", "", plain)
                preview = " ".join(plain.split())
                hint("  Last answer: " + (preview[:140] + "…" if len(preview) > 140 else preview))
        self.console.print(
            Capped(
                keys_line(
                    [
                        ("enter", "send"),
                        ("alt+enter", "newline"),
                        ("/", "commands"),
                        ("ctrl+d", "back to menu" if self.from_menu else "quit"),
                    ]
                )
            )
        )
        self.console.print()

    def _scrub_input(self, text: str) -> str:
        """Typed input as it may be written to history.txt: secrets replaced."""
        if not secret_scan.enabled(self.cfg):
            return text
        return secret_scan.redact_text(text, secret_scan.known_keys(self.cfg))

    # Main loop -----------------------------------------------------------------
    def run(self) -> None:
        try:
            self._run()
        finally:
            if self.tool_session is not None:
                self.tool_session.close()  # MCP servers end with the chat, not the program

    def _run(self) -> None:
        self.header()
        # A private chat keeps typed prompts in memory only: no history.txt, nothing on ↑.
        history = None if self.no_history else str(ensure_dir(data_dir()) / "history.txt")
        session = chat_prompt(
            history,
            lambda: configured_refs(self.cfg),
            self.toolbar,
            prompt_names=lambda: list(prompts.all_prompts()),
            scrub=self._scrub_input,
        )
        draft = ""
        while True:
            if self.cap is not None and self.cap.hit:
                break  # the run's --max-cost was reached: end the chat, the command exits 3
            try:
                text = session.prompt(PROMPT_MESSAGE, default=draft)
            except KeyboardInterrupt:
                draft = ""
                continue
            except EOFError:
                break
            except PaletteRequested as asked:
                chosen = open_palette(self.palette_items())
                if chosen is None:
                    draft = asked.text
                    continue
                if not chosen.run:
                    draft = chosen.text
                    continue
                text = chosen.text
            draft = ""
            text = text.strip()
            if not text:
                continue
            if text.startswith("/"):
                if self.command(text) == "exit":
                    break
                continue
            if text.startswith("@") and len(text) > 1 and not text.startswith("@@"):
                self.run_prompt(text)
                continue
            self.send(text.removeprefix("@") if text.startswith("@@") else text)
        self.goodbye()

    def palette_items(self):
        aliases = self.cfg.get("aliases")
        alias_map = (
            {k: str(v) for k, v in aliases.items() if isinstance(k, str)}
            if isinstance(aliases, dict)
            else {}
        )
        return collect_items(
            SLASH_COMMANDS,
            {name: p.description for name, p in prompts.all_prompts().items()},
            configured_refs(self.cfg),
            alias_map,
            [(r.id, r.title, r.model) for r in history.recent(8)],
        )

    def goodbye(self) -> None:
        spent = fmt_money(self.cfg, self.session_cost)
        replies = f"{self.turns} repl{'y' if self.turns == 1 else 'ies'}"
        self.console.print(Text(f"  {replies} · {spent} this session", style="k.dim"))
        if self.record and self.save_history and self.turns:
            hint(
                f"  Saved as chat {self.record.id}. Continue later: kunji chat --resume "
                f"{self.record.id}"
            )
        latest = upgrade.available(self.cfg)
        if latest:
            hint(f"  kunji {latest} is available — upgrade: kunji upgrade")
            hint("  " + t("upgrade.whats_new_url", url=upgrade.changelog_url(latest)))

    # Sending -------------------------------------------------------------------
    def budget_allows(self, spec: ProviderSpec) -> bool:
        return budget_allows(self.cfg, spec, self.warned_budget)

    def conversation_tokens(self, ref: str | None = None) -> int:
        """Tokens the next request will send: the last answer's real count plus what came after.

        Without a real count for `ref` (none yet, the provider reported none, or another model
        produced it, since tokenizers differ) the whole history is estimated instead.
        """
        ref = ref or self.ref
        if (
            self.known_tokens is not None
            and self.known_ref == ref
            and 0 < self.known_messages <= len(self.messages)
        ):
            fresh = self.messages[self.known_messages :]
            known = min(self.known_tokens, MAX_TOKENS)
            return known + sum(m.estimated_tokens() for m in fresh)
        return estimate_tokens(self.system) + sum(m.estimated_tokens() for m in self.messages)

    def forget_token_count(self) -> None:
        """Drop the last real count after the history or system prompt changed under it."""
        self.known_tokens = None
        self.known_messages = 0
        self.known_ref = None

    def warn_context(self, spec: ProviderSpec | None = None, model: str | None = None) -> None:
        """Warn once per model and chat when the conversation nears the model's context window."""
        spec, model = spec or self.spec, model or self.model
        ref = f"{spec.id}:{model}"
        if ref in self.warned_context:
            return
        limit = self.catalog.context_for(spec.id, model, spec.openrouter_prefix)
        if limit is None:
            return
        tokens = self.conversation_tokens(ref)
        if tokens < limit * CONTEXT_WARN_AT:
            return
        self.warned_context.add(ref)
        warn(
            f"This chat is ~{fmt_tokens(tokens)} tokens; {model}'s limit is "
            f"~{fmt_tokens(limit)}. /new starts fresh.",
            "Or switch to a model with a bigger context window: /model provider:model",
        )

    def run_prompt(self, line: str) -> None:
        name, _, rest = line[1:].partition(" ")
        try:
            prompt = prompts.get(name)
            content = prompts.render(prompt, rest)
        except prompts.PromptError as exc:
            error(str(exc), exc.hint)
            return
        hint(f"  Using @{prompt.name}: {prompt.description}")
        self.send(content, title=line)

    def send(
        self,
        text: str,
        already_added: bool = False,
        title: str | None = None,
        using: tuple[ProviderSpec, str] | None = None,
        images: list[ImagePart] | None = None,
    ) -> bool:
        """Send a message and return whether it was answered.

        `using` answers this one turn with another model (no fallbacks). With `already_added`
        the question is already in the history and stays there if the turn fails.
        `images` are sent along with any images among the pending /file attachments.
        """
        spec, model = using or (self.spec, self.model)
        if not self.budget_allows(spec):
            return False
        attached = list(self.pending)
        if not already_added and secret_scan.enabled(self.cfg):
            checked = self.check_secrets(text, attached)
            if checked is None:
                hint("  " + t("secrets.cancelled"))
                return False
            text, attached = checked
        if not already_added:
            pics = [*(images or []), *attachments.images_of(attached)]
            try:
                attachments.check_images([i for i in pics if i.sendable])
            except attachments.AttachmentError as exc:
                error(str(exc))
                return False
            self.messages.append(
                Message("user", attachments.with_files(text, attached), images=pics)
            )
        self.warn_context(spec, model)
        result = self._answer_with_fallback(using) if using else self._answer_with_fallback()
        if result is None:
            if already_added:
                hint("  Nothing was sent. Your chat is unchanged.")
                return False
            self.messages.pop()
            hint("  Your message was not sent. Press ↑ to edit and try again.")
            return False
        if attached:
            self.pending.clear()
        if self.record is None and self.save_history:
            self.record = history.new_record(self.ref, self.system)
            names = ", ".join(a.path.name for a in attached)
            shown = title or (text if text.strip() else f"Files: {names}")
            if secret_scan.enabled(self.cfg):
                shown = secret_scan.redact_text(shown, secret_scan.known_keys(self.cfg))
            self.record.title = history.make_title(shown)
        if result.thinking:
            self.console.print(thought_summary(result.thinking_seconds, thinking_tokens(result)))
        if result.text:
            meta = answer_meta(result)
            if result.thinking and self.cfg.get("chat.save_thinking", False) is True:
                meta["thinking"] = result.thinking
            self.messages.append(Message("assistant", result.text, meta, thinking=result.thinking))
            self.console.print(Capped(answer(result.text)))
            self.save()
        if (
            result.usage.estimated
            or not result.usage.input_tokens
            # The loop ended after tools ran (or a request failed): the last real count was for a
            # request made before the newest messages, so it cannot stand for the history.
            or (isinstance(result, AgentResult) and result.stopped)
        ):
            self.known_tokens = None
        else:
            # Reasoning tokens are billed as output but are not kept in the history.
            last = (
                result.last_usage
                if isinstance(result, AgentResult) and result.last_usage
                else result.usage
            )
            kept = last.output_tokens - (
                last.reasoning_tokens
                if isinstance(result, AgentResult)
                else thinking_tokens(result)
            )
            self.known_tokens = min(
                last.input_tokens + (max(0, kept) if result.text else 0), MAX_TOKENS
            )
            self.known_messages = len(self.messages)
            self.known_ref = result.ref
        self.console.print(meta_line(result, self.cfg))
        if self.cap is not None and (result.capped or self.cap.overrun):
            warn(self.cap.stopped_message())
        self.console.print()
        self.turns += 1
        if result.cost_usd is None:
            self.unpriced += 1
        else:
            self.session_cost += result.cost_usd
        return True

    def check_secrets(
        self, text: str, attached: list[attachments.Attachment]
    ) -> tuple[str, list[attachments.Attachment]] | None:
        """Warn about likely secrets. Returns the (text, files) to send, or None to cancel."""
        known = secret_scan.known_keys(self.cfg)
        findings = secret_scan.scan_message(text, attached, known)
        if not findings:
            return text, attached
        self.console.print(secret_scan.card(findings))
        choice = pick(
            t("secrets.prompt"),
            [
                questionary_choice(t("secrets.redact"), "redact"),
                questionary_choice(t("secrets.send"), "send"),
                questionary_choice(t("secrets.cancel"), "cancel"),
            ],
        )
        if choice == "send":
            return text, attached
        if choice == "redact":
            return (
                secret_scan.redact_text(text, known),
                secret_scan.redact_attachments(attached, known),
            )
        return None

    def _answer_with_fallback(
        self, using: tuple[ProviderSpec, str] | None = None
    ) -> TurnResult | None:
        # An explicit one-turn model is asked for by name, so it never falls back to others.
        chain = [using] if using else fallback_chain(self.cfg, self.spec, self.model)
        for index, (spec, model) in enumerate(chain):
            view = StreamView(motion=self.cfg.motion)
            if index:  # the first model was checked in send(); fallbacks may have smaller windows
                self.warn_context(spec, model)
            try:
                if self.tool_session is not None:
                    return chat_tools.run_turn(self, spec, model, view)
                with stream_live(view, self.console):
                    result = stream_turn(
                        self.cfg,
                        spec,
                        model,
                        chat_tools.plain(self.messages, self.tool_session),
                        self.system,
                        on_text=lambda t, v=view: setattr(v, "text", v.text + t),
                        catalog=self.catalog,
                        on_wait=lambda n, v=view: setattr(v, "countdown", n or None),
                        cap=self.cap,
                        on_thinking=lambda s, v=view: setattr(v, "thinking", v.thinking + s),
                        reasoning=self.reasoning,
                    )
                return result
            except ProviderError as exc:
                last = index == len(chain) - 1
                if exc.retryable and not view.text and not last:
                    nxt = chain[index + 1]
                    warn(f"{exc.message}", f"Trying fallback {nxt[0].id}:{nxt[1]}")
                    continue
                show_provider_error(exc, spec=spec, model=model, in_chat=True)
                return None
        return None

    def save(self) -> bool:
        """Write the chat to disk. False means nothing was written (off, empty, or a disk error)."""
        # An emptied chat (every question undone) is still saved, so the file matches the screen.
        if not self.save_history or (not self.messages and self.record is None):
            return False
        if self.record is None:
            self.record = history.new_record(self.ref, self.system)
        self.record.model = self.ref
        self.record.system = self.system
        known = secret_scan.known_keys(self.cfg) if secret_scan.enabled(self.cfg) else None
        self.record.messages = [
            {
                "role": m.role,
                "content": m.content
                if known is None
                else secret_scan.redact_text(m.content, known),
                **({"images": [i.to_ref() for i in m.images]} if m.images else {}),
                **({"meta": m.meta} if m.meta else {}),
                **chat_tools.saved_fields(m),
            }
            for m in self.messages
        ]
        dirty: list[bool] = []
        try:
            history.save(self.record, dirty)
        except (OSError, history.HistoryError) as exc:
            warn(f"Could not save this chat: {exc}")
            return
        if dirty:
            warn(
                "The search index could not be cleaned, so it may still hold the removed text.",
                f"Close other kunji processes and delete {history_index.index_path()}"
                " (or run: kunji history reindex).",
            )
            return False
        return True

    # Slash commands ------------------------------------------------------------
    COMMAND_HANDLERS: dict[str, str] = {
        "/help": "cmd_help",
        "/model": "cmd_model",
        "/models": "cmd_models",
        "/system": "cmd_system",
        "/cost": "cmd_cost",
        "/tokens": "cmd_tokens",
        "/context": "cmd_context",
        "/retry": "cmd_retry",
        "/edit": "cmd_edit",
        "/undo": "cmd_undo",
        "/branch": "cmd_branch",
        "/copy": "cmd_copy",
        "/clear": "cmd_clear",
        "/save": "cmd_save",
        "/new": "cmd_clear",
        "/file": "cmd_file",
        "/history": "cmd_history",
        "/prompts": "cmd_prompts",
        "/tools": "cmd_tools",
        "/think": "cmd_think",
        "/thoughts": "cmd_thoughts",
    }
    EXIT_COMMANDS: tuple[str, ...] = ("/exit", "/quit", "/q")

    @classmethod
    def registered_commands(cls) -> list[str]:
        return list(cls.COMMAND_HANDLERS) + list(cls.EXIT_COMMANDS)

    def command(self, line: str) -> str | None:
        name, _, arg = line.partition(" ")
        arg = arg.strip()
        if name in self.EXIT_COMMANDS:
            return "exit"
        handler_name = self.COMMAND_HANDLERS.get(name)
        if handler_name is None:
            error(f"Unknown command {name}", "Type /help to see all commands")
            return None
        getattr(self, handler_name)(arg)
        return None

    def cmd_help(self, _: str) -> None:
        rows = [[cmd, desc] for cmd, desc in SLASH_COMMANDS.items()]
        cols = [Column("Command", min_width=8), Column("What it does", min_width=12, ratio=1)]
        self.console.print(ResponsiveTable(cols, rows, title="Commands"))
        self.console.print(
            Capped(
                keys_line(
                    [
                        ("enter", "send"),
                        ("alt+enter / ctrl+j", "newline"),
                        ("↑", "history"),
                        ("ctrl+r", "search history"),
                        ("ctrl+k", "command palette"),
                        ("ctrl+c", "stop reply"),
                        ("ctrl+d", "quit"),
                    ]
                )
            )
        )
        self.console.print()

    def cmd_model(self, arg: str) -> None:
        if not arg:
            refs = configured_refs(self.cfg)[:12]
            hint(f"  Current: {self.ref}")
            if refs:
                hint("  Try: " + "  ".join(refs[:6]))
            hint("  Usage: /model provider:model or an alias   (tab completes)")
            return
        try:
            spec, model = resolve_ref(self.cfg, arg)
        except ProviderError as exc:
            show_provider_error(exc, in_chat=True)
            return
        if spec.needs_key and not key_for(spec)[0]:
            error(f"No API key for {spec.name}", f"Add one: kunji keys add {spec.id}")
            return
        self.spec, self.model = spec, model
        success(f"Switched to {self.ref}", "conversation kept")

    def cmd_models(self, arg: str) -> None:
        try:
            with Steps() as steps, make_provider(self.spec, cfg=self.cfg) as provider:
                models = steps.run(
                    f"Fetching models from {self.spec.name}",
                    provider.list_models,
                    done=lambda m: f"{len(m)} models",
                )
        except ProviderError as exc:
            show_provider_error(exc, spec=self.spec, in_chat=True)
            return
        save_models_cache(self.spec.id, models)
        shown = [m for m in models if arg.lower() in m.lower()] if arg else models
        rows = [[m, "current" if m == self.model else ""] for m in shown[:40]]
        selected = next((i for i, r in enumerate(rows) if r[0] == self.model), None)
        self.console.print(
            ResponsiveTable(
                [Column("Model", min_width=12, ratio=1), Column("", priority=1, min_width=7)],
                rows,
                selected=selected,
                title=f"{self.spec.name} models",
            )
        )
        if len(shown) > 40:
            hint(f"  …and {len(shown) - 40} more. Filter: /models <text>")
        hint("  Switch: /model " + self.spec.id + ":<model>")

    def cmd_system(self, arg: str) -> None:
        if not arg:
            source = f" (from @{self.system_source})" if self.system_source else ""
            hint(f"  System prompt{source}: {self.system or '(none)'}")
            hint("  Set: /system You are a concise assistant.   Use a saved prompt: /system @name")
            hint("  Clear: /system off")
            return
        source = None
        if prompts.preset_ref(arg):
            try:
                source, text = prompts.system_from_preset(arg)
            except prompts.PromptError as exc:
                error(str(exc), exc.hint)
                return
        else:
            text = "" if arg.lower() in {"off", "none", "clear"} else arg
        self.system = text
        self.system_source = source
        self.project = None  # the project instructions were part of what was just replaced
        self.forget_token_count()  # the last real count included the old system prompt
        success(
            "System prompt cleared"
            if not self.system
            else f"System prompt set from @{source}"
            if source
            else "System prompt updated"
        )

    def cmd_context(self, _: str) -> None:
        found = self.project
        if found is None:
            hint("  " + t("project.none"))
            return
        hint("  " + project_files.describe(found))
        hint(f"  {found.path}")
        if found.truncated:
            hint("  " + t("project.truncated", name=found.name, kb=project_files.MAX_BYTES // 1024))
        hint("  " + t("project.edit_note"))

    def cmd_cost(self, _: str) -> None:
        status = usage.check_budget(self.cfg, self.spec.id)
        rows = [
            (
                "Session",
                fmt_money(self.cfg, self.session_cost)
                + (f" +{self.unpriced}?" if self.unpriced else ""),
                0,
            ),
            (f"Today {self.spec.id}", fmt_money(self.cfg, usage.spent_today_usd(self.spec.id)), 2),
            ("Today all", fmt_money(self.cfg, usage.spent_today_usd()), 1),
        ]
        if status.state != "none":
            rows.append(
                (
                    "Budget",
                    fmt_money(self.cfg, None, display_amount=status.limit) + f" ({status.scope})",
                    3,
                )
            )
        price = self.catalog.price_for(self.spec.id, self.model, self.spec.openrouter_prefix)
        rows.append(
            (
                "Price / 1M",
                "unknown"
                if price is None
                else f"{fmt_money(self.cfg, price.input)} in · "
                f"{fmt_money(self.cfg, price.output)} out",
                4,
            )
        )
        self.console.print(Strip(rows, title="Cost"))
        if price is None:
            hint("  No known price for this model. Set one: see docs/CONFIG.md (pricing)")

    def cmd_tokens(self, _: str) -> None:
        tokens = self.conversation_tokens()
        if self.pending:
            tokens += estimate_tokens(attachments.with_files("", self.pending))
            tokens += IMAGE_TOKEN_ESTIMATE * len(attachments.images_of(self.pending))
        if tokens <= 0:
            hint("  Nothing in this conversation yet.")
            return
        line = f"  ~{tokens:,} tokens in this conversation"
        price = self.catalog.price_for(self.spec.id, self.model, self.spec.openrouter_prefix)
        if price is None:
            line += " · price unknown"
        else:
            cost = tokens * price.input / 1_000_000
            line += f" · next message input ≈ {fmt_money(self.cfg, cost)}"
        hint(line)
        limit = self.catalog.context_for(self.spec.id, self.model, self.spec.openrouter_prefix)
        if limit:
            share = tokens * 100 // limit
            hint(f"  {'<1' if share < 1 else share}% of the model's context window")
        hint("  Tip: /new starts a fresh conversation")

    def cmd_retry(self, arg: str) -> None:
        if not self.messages:
            hint("  Nothing to retry yet.")
            return
        using = None
        if arg.strip():  # check the model before touching the history
            try:
                using = resolve_ref(self.cfg, arg.strip())
            except ProviderError as exc:
                show_provider_error(exc, in_chat=True)
                return
            if using[0].needs_key and not key_for(using[0])[0]:
                error(f"No API key for {using[0].name}", f"Add one: kunji keys add {using[0].id}")
                return
        old_answer: list[Message] = []
        counts = (self.known_tokens, self.known_messages, self.known_ref)
        asked = chat_tools.last_question(self.messages)
        if asked is not None and asked + 1 < len(self.messages):  # the answer, tool steps included
            old_answer = self.messages[asked + 1 :]
            del self.messages[asked + 1 :]
            self.forget_token_count()
        if asked is not None:
            sent = self.send(self.messages[asked].content, already_added=True, using=using)
            if not sent and old_answer:  # keep the old answer until a new one lands
                self.messages.extend(old_answer)
                self.known_tokens, self.known_messages, self.known_ref = counts

    def cmd_edit(self, _: str) -> None:
        index = chat_tools.last_question(self.messages)
        if index is None:
            hint("  Nothing to edit yet.")
            return
        removed = self.messages[index:]
        original = removed[0].content
        base = original
        if self.edit_draft and self.edit_draft[0] is removed[0]:
            base = self.edit_draft[1]  # reopen the draft from the failed resend
        try:
            edited = editor.edit_text(base, original=original)
        except editor.EditorError as exc:
            error(str(exc), "Set $VISUAL or $EDITOR to your editor, e.g. export EDITOR=nano")
            return
        except KeyboardInterrupt:
            hint("  Edit cancelled.")
            return
        if edited is None:
            hint("  No changes, nothing sent.")
            return
        self.edit_draft = None
        files = list(self.pending)  # send() clears these once it has an answer
        del self.messages[index:]
        self.forget_token_count()
        self.send(edited, title=edited, images=list(removed[0].images))
        if len(self.messages) <= index + 1:
            # The send failed, or was stopped before any answer arrived. Put the old turn back
            # so memory matches the saved chat, and keep the edit as a draft.
            del self.messages[index:]
            self.messages.extend(removed)
            self.pending[:] = files
            self.forget_token_count()
            self.edit_draft = (removed[0], edited)
            hint("  Your edit is kept. Run /edit to reopen it.")

    def cmd_undo(self, _: str) -> None:
        index = chat_tools.last_question(self.messages)
        if index is None:
            hint("  Nothing to undo yet.")
            return
        removed = self.messages[index:]
        del self.messages[index:]
        # Anything tied to the removed messages goes too: the token count covered them, and an
        # unsent /edit draft belonged to the question. Pending /file attachments are for the next
        # message, not for these, so they stay.
        self.forget_token_count()
        if self.edit_draft and any(self.edit_draft[0] is m for m in removed):
            self.edit_draft = None
        if self.record is not None and self.record.branch_at is not None:
            self.record.branch_at = min(self.record.branch_at, len(self.messages))
        self.save()
        success(
            "Removed your last question and its answer",
            "Tokens and cost already spent stay in /cost and your usage history (not refunded)",
        )

    def cmd_branch(self, _: str) -> None:
        if not self.save_history:
            if self.no_history:
                error(
                    "Can't branch a private chat.",
                    "Nothing is saved with --no-history, so there is no original to keep. "
                    "Start without --no-history to use /branch.",
                )
            else:
                error(
                    "Can't branch while saving chats is turned off.",
                    "Turn it on: kunji config set chat.history true",
                )
            return
        if not self.messages:
            hint("  Nothing to branch yet.")
            return
        if not self.save() or self.record is None:  # the original, exactly as it is now
            error("Could not branch: the current chat could not be saved.", "Nothing changed.")
            return
        parent = self.record
        branch = history.new_record(self.ref, self.system)
        branch.title = parent.title
        branch.messages = copy.deepcopy(parent.messages)
        branch.parent_id = parent.id
        branch.branch_at = len(branch.messages)
        was_resumed = self.resumed
        self.record = branch
        self.resumed = False
        if not self.save():
            self.record = parent
            self.resumed = was_resumed
            error(
                "Could not branch: the new chat could not be saved.",
                f"Staying in the original chat ({parent.id}).",
            )
            return
        success(
            f"Branched into a new chat: {branch.id}",
            f"The original stays as {parent.id}. See it with: kunji history show {branch.id}",
        )

    def cmd_copy(self, arg: str) -> None:
        words = arg.split()
        if words and words[0] not in ("all", "code"):
            error(t("copy.usage", arg=arg), t("copy.usage_hint"))
            return
        if len(words) > 2 or (words and words[0] == "all" and len(words) > 1):
            error(t("copy.usage", arg=arg), t("copy.usage_hint"))
            return
        for message in reversed(self.messages):
            if message.role == "assistant":
                break
        else:
            hint("  " + t("copy.none"))
            return
        if words[:1] != ["code"]:
            if self._to_clipboard(message.content):
                success(t("copy.latest"))
            return
        blocks = code_blocks(message.content)
        if not blocks:
            warn(t("copy.no_code"))
            return
        number = len(blocks)  # plain `/copy code` takes the last block
        if len(words) == 2:
            if not words[1].isdecimal() or not 1 <= int(words[1]) <= len(blocks):
                error(
                    t("copy.bad_number", index=words[1]),
                    t("copy.bad_number_hint", count=len(blocks)),
                )
                return
            number = int(words[1])
        block = blocks[number - 1]
        if self._to_clipboard(block.code):
            success(t("copy.code", index=number, language=block.language))

    def _to_clipboard(self, text: str) -> bool:
        try:
            pyperclip.copy(text)
        except (pyperclip.PyperclipException, OSError):
            warn(t("copy.failed"))
            return False
        return True

    def cmd_think(self, arg: str) -> None:
        level = arg.strip().lower()
        if not level:
            hint("  " + t("chat.think.current", level=self.reasoning))
            hint("  " + t("chat.think.usage"))
            return
        if level not in REASONING_LEVELS:
            error(t("chat.think.unknown", level=arg.strip()), t("chat.think.usage"))
            return
        self.reasoning = level
        success(t("chat.think.set", level=level))

    def cmd_thoughts(self, _: str) -> None:
        for message in reversed(self.messages):
            if message.role != "assistant":
                continue
            thinking = message.thinking or str((message.meta or {}).get("thinking") or "")
            if not thinking:
                hint("  " + t("chat.thoughts.none"))
                return
            self.console.print(Text("  " + t("chat.thoughts.title"), style="k.dim"))
            self.console.print(Capped(Text(thinking, style="k.dim")))
            self.console.print()
            return
        hint("  " + t("chat.thoughts.none"))

    def cmd_clear(self, _: str) -> None:
        self.messages.clear()
        self.edit_draft = None
        self.pending.clear()
        self.warned_context.clear()
        self.forget_token_count()
        self.record = None
        self.resumed = False
        success("Started a new conversation")

    def cmd_file(self, arg: str) -> None:
        if not arg:
            if not self.pending:
                hint("  Usage: /file path/to/file.py   (tab completes paths; repeat for more)")
                return
            for a in self.pending:
                hint(f"  📎 {a.display}  {a.size / 1000:.1f} KB{' (image)' if a.image else ''}")
            hint("  These go with your next message. Remove them: /file clear")
            return
        if arg == "clear":
            self.pending.clear()
            success("Attachments removed")
            return
        import shlex

        try:
            paths = shlex.split(arg, posix=False)
        except ValueError:
            paths = [arg]
        try:
            items = [attachments.load(p) for p in paths]
            attachments.check_total(self.pending + items)
        except (attachments.AttachmentError, OSError) as exc:
            error(str(exc))
            return
        self.pending += items
        for a in items:
            kind = f"{a.image.media_type.removeprefix('image/').upper()} image, " if a.image else ""
            success(
                f"Attached {a.display}",
                f"{kind}{a.size / 1000:.1f} KB, sent with your next message",
            )
        if attachments.images_of(items) and (
            self.catalog.supports_images(self.spec.id, self.model, self.spec.openrouter_prefix)
            is False
        ):
            warn(
                f"{self.ref} cannot read images.",
                "Switch to a model with vision first: /model provider:model",
            )

    def cmd_history(self, arg: str) -> None:
        records = history.search(arg) if arg else None
        rows_src = [h.record for h in records] if records is not None else history.list_all()
        rows = [
            [
                r.id,
                r.title,
                r.model.split(":", 1)[-1],
                str(r.turns),
                time.strftime("%d %b %H:%M", time.localtime(r.updated)),
            ]
            for r in rows_src[:10]
        ]
        self.console.print(
            ResponsiveTable(
                [
                    Column("ID", min_width=6),
                    Column("Title", min_width=12, ratio=1),
                    Column("Model", priority=2, min_width=8),
                    Column("Msgs", priority=3, min_width=4, justify="right"),
                    Column("Updated", priority=1, min_width=12),
                ],
                rows,
                title="Search results" if arg else "Recent chats",
                compact=True,
                empty="No saved chats yet." if not arg else "Nothing matched.",
            )
        )
        hint("  Continue one: exit, then kunji chat --resume <id>")

    def cmd_tools(self, arg: str) -> None:
        chat_tools.command(self, arg)

    def cmd_prompts(self, _: str) -> None:
        rows = [
            [f"@{p.name}", p.description, "built-in" if p.builtin else "yours"]
            for p in prompts.all_prompts().values()
        ]
        self.console.print(
            ResponsiveTable(
                [
                    Column("Prompt", min_width=8),
                    Column("What it does", min_width=12, ratio=1),
                    Column("", priority=2, min_width=8),
                ],
                rows,
                title="Saved prompts",
                compact=True,
            )
        )
        hint("  Use one: @explain <text>   Create your own: kunji prompts add <name>")

    def cmd_save(self, arg: str) -> None:
        if not self.messages:
            hint("  Nothing to save yet.")
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M")
        path = Path(arg or f"kunji-chat-{stamp}.md").expanduser()
        lines = [f"# kunji chat · {self.ref} · {time.strftime('%Y-%m-%d %H:%M')}", ""]
        for m in self.messages:
            if m.results is not None or (m.calls and not m.content):
                continue  # tool steps are not part of the export
            lines += [f"## {'You' if m.role == 'user' else 'Assistant'}", "", m.content, ""]
            lines += [f"*[image: {i.name}, {i.media_type}]*" for i in m.images]
            lines += [""] if m.images else []
        try:
            path.write_text("\n".join(lines), encoding="utf-8")
        except OSError as exc:
            error(f"Could not save: {exc}")
            return
        success(f"Saved to {path}")

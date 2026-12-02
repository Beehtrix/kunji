"""`kunji do`: describe a command, review it, then run it.

Nothing runs without an explicit Run on the confirm card. The card defaults to Cancel, and no
flag, environment variable or config key skips it. `shellrun.execute` is the only function that
starts a process.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import questionary
from rich.text import Text

from kunji import editor, history, shellrun
from kunji.config import Config, data_dir, ensure_dir
from kunji.engine import TurnResult, fallback_chain, stream_turn
from kunji.i18n import t
from kunji.providers import Message, ProviderError, resolve_ref
from kunji.shellrisk import LABELS, Risk, assess
from kunji.ui import Capped, error, get_console, hint, warn
from kunji.ui.components import Card
from kunji.ui.input import picker_style

POSIX_SHELLS = ("bash", "zsh", "fish", "sh", "dash", "ksh")
POWERSHELLS = ("pwsh", "powershell")
KNOWN_SHELLS = (*POSIX_SHELLS, *POWERSHELLS, "cmd")


class ShellError(Exception):
    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


@dataclass
class ShellInfo:
    name: str
    family: str  # "posix", "powershell" or "cmd"
    os_name: str
    release: str = ""
    wsl: bool = False

    @property
    def os_text(self) -> str:
        text = f"{self.os_name} {self.release}".strip()
        return f"{text} (WSL)" if self.wsl else text


@dataclass
class Proposal:
    command: str
    explanation: str = ""
    labels: list[str] = field(default_factory=list)


def _family(name: str) -> str:
    base = name.lower().removesuffix(".exe")
    if base in POWERSHELLS:
        return "powershell"
    return "cmd" if base == "cmd" else "posix"


def _read_proc_version() -> str:
    try:
        return Path("/proc/version").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def detect_shell(
    override: str | None = None,
    *,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    proc_version: str | None = None,
    release: str | None = None,
) -> ShellInfo:
    """Work out the OS and shell. It is a guess; `--shell` and `do.shell` override it."""
    import platform as platform_module

    plat = platform if platform is not None else sys.platform
    env = os.environ if env is None else env
    os_name = {"win32": "Windows", "darwin": "macOS"}.get(plat, "Linux")
    if release is None:
        release = platform_module.release()
    wsl = False
    if plat.startswith("linux"):
        version = _read_proc_version() if proc_version is None else proc_version
        wsl = "microsoft" in version.lower()

    def info(name: str) -> ShellInfo:
        return ShellInfo(name, _family(name), os_name, release, wsl)

    if override and override.strip():
        name = override.strip().lower().removesuffix(".exe")
        if name not in KNOWN_SHELLS:
            raise ShellError(
                f"Unknown shell '{override}'.", f"Use one of: {', '.join(KNOWN_SHELLS)}"
            )
        return info(name)
    if plat == "win32":
        if env.get("MSYSTEM"):
            return info(os.path.basename(env.get("SHELL", "")).removesuffix(".exe") or "bash")
        if env.get("PROMPT"):
            return info("cmd")
        if env.get("PSModulePath"):
            return info("pwsh" if which("pwsh") else "powershell")
        for candidate in POWERSHELLS:
            if which(candidate):
                return info(candidate)
        return info("cmd")
    return info(os.path.basename(env.get("SHELL", "")) or "sh")


def system_prompt(info: ShellInfo, cwd: str, home: str, share_cwd: bool = True) -> str:
    lines = [
        f"Reply with exactly one command for {info.name} on {info.os_text}. No markdown.",
        "Reply with only a JSON object: "
        '{"command": "...", "explanation": "one short sentence", '
        '"risk": ["read-only" | "changes files" | "needs admin" | "network" | "destructive"]}.',
        "The command must be a single line. If several steps are needed, chain them with "
        "`&&` or `;`. Do not use here-documents or multi-line scripts.",
        "Prefer tools that ship with the OS. Never explain outside the JSON.",
    ]
    if share_cwd:
        lines.append(f"Current folder: {cwd}. Home folder: {home}.")
    return "\n".join(lines)


_FENCE = re.compile(r"^```[a-zA-Z]*\s*\n(.*?)\n?```\s*$", re.DOTALL)


# Joiners that Indic scripts and emoji sequences need. They change no word on the card.
_JOINERS = {"\u200c", "\u200d"}
_BIDI = set("\u200e\u200f\u061c\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def has_unsafe_chars(text: str) -> bool:
    """True when `text` has a line break, a control or invisible format character
    (zero-width space, bidi override). The joiners U+200C and U+200D are allowed.

    The card must show exactly what runs. Rich hides some control characters and passes
    escape sequences to the terminal, so none of them are allowed in a command (tab is fine).
    """
    return any(
        (unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") and c != "\t" and c not in _JOINERS)
        or c in _BIDI
        for c in text
    )


def clean_text(text: str) -> str:
    """`text` on one line with control and invisible characters turned into spaces."""
    return " ".join("".join(" " if has_unsafe_chars(c) else c for c in text).split())


def parse_reply(text: str) -> Proposal | None:
    """Read the model's JSON reply. None when it has no usable single-line command."""
    body = text.strip()
    fenced = _FENCE.match(body)
    if fenced:
        body = fenced.group(1).strip()
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    command = data.get("command")
    if not isinstance(command, str):
        return None
    command = command.strip()
    if not command or has_unsafe_chars(command):
        return None
    explanation = data.get("explanation")
    risk = data.get("risk")
    labels = [r for r in risk if r in LABELS] if isinstance(risk, list) else []
    explanation = clean_text(explanation) if isinstance(explanation, str) else ""
    return Proposal(command, explanation, labels)


# Prompts. Tests replace these two functions; they are the only places the user is asked. ------


def ask_action(high: bool) -> str | None:
    """Run, Edit or Cancel. Cancel is the default; Esc, Ctrl+C and EOF all mean cancel (None)."""
    run_title = t("do.choice.run_twice") if high else t("do.choice.run")
    try:
        return questionary.select(
            t("do.question"),
            choices=[
                questionary.Choice(run_title, value="run"),
                questionary.Choice(t("do.choice.edit"), value="edit"),
                questionary.Choice(t("do.choice.cancel"), value="cancel"),
            ],
            default="cancel",
            style=picker_style(),
            qmark="◆",
            pointer="❯",
            instruction=t("picker.hint"),
            use_shortcuts=False,
        ).unsafe_ask()
    except (KeyboardInterrupt, EOFError):
        return None


def ask_word() -> str | None:
    """The second step for a high-risk command: the user types the word run."""
    return questionary.text(t("do.confirm_word"), style=picker_style(), qmark="◆").unsafe_ask()


# The card ---------------------------------------------------------------------------------------


def show_card(info: ShellInfo, command: str, explanation: str, risk: Risk) -> None:
    style = {"low": "k.ok", "medium": "k.warn", "high": "k.err"}[risk.level]
    labels = ", ".join(sorted(risk.labels)) or t("do.risk.none")
    rows: list[tuple[str, object]] = [
        (t("do.card.command"), Text(command, style="bold")),
        (t("do.card.shell"), f"{info.name} · {info.os_text}"),
    ]
    if explanation:
        rows.append((t("do.card.why"), explanation))
    rows.append((t("do.card.risk"), Text(f"{risk.level} · {labels}", style=style)))
    if risk.reasons:
        rows.append((t("do.card.checks"), "; ".join(risk.reasons)))
    if "unknown" in risk.labels:
        rows.append(("", Text(t("do.unknown"), style="k.err")))
    get_console().print(Card(rows, title=t("do.card.title")))


def _notice_once(share_cwd: bool) -> None:
    marker = data_dir() / "do-notice-shown"
    if marker.exists():
        return
    hint("  " + (t("do.privacy") if share_cwd else t("do.privacy_no_cwd")))
    try:
        ensure_dir(marker.parent)
        marker.write_text("1", encoding="utf-8")
    except OSError:
        pass


def _ask_model(
    cfg: Config,
    request: str,
    model: str | None,
    system: str,
    transport: httpx.BaseTransport | None,
) -> TurnResult | None:
    from kunji.chat import budget_allows

    spec, model_id = resolve_ref(cfg, model)
    chain = [(spec, model_id)] if model else fallback_chain(cfg, spec, model_id)
    console = get_console()
    warned: set[str] = set()
    for index, (cand, cand_model) in enumerate(chain):
        if not budget_allows(cfg, cand, warned):
            return None
        try:
            with console.status(Text(t("do.thinking"), style="k.dim"), spinner="dots"):
                return stream_turn(
                    cfg,
                    cand,
                    cand_model,
                    [Message("user", request)],
                    system,
                    transport=transport,
                )
        except ProviderError as exc:
            if exc.retryable and index < len(chain) - 1:
                nxt = chain[index + 1]
                warn(exc.message, f"Trying fallback {nxt[0].id}:{nxt[1]}")
                continue
            error(exc.message, exc.hint)
            return None
    return None


def _save(
    cfg: Config,
    no_history: bool,
    request: str,
    result: TurnResult,
    summary: str,
) -> None:
    from kunji.chat import answer_meta

    if no_history or not bool(cfg.get("chat.history", True)):
        return
    record = history.new_record(result.ref, "")
    record.title = history.make_title(f"do: {request}")
    record.messages = [
        {"role": "user", "content": request},
        {"role": "assistant", "content": summary, "meta": answer_meta(result)},
    ]
    try:
        history.save(record)
    except OSError as exc:
        warn(f"Could not save this chat: {exc}")


def _summary(
    command: str, risk: Risk, choice: str, outcome: str, edited: bool, raw: str = ""
) -> str:
    if not command:
        return f"No usable command in the reply.\n\n{raw}".strip()
    labels = ", ".join(sorted(risk.labels)) or "none"
    lines = [f"```\n{command}\n```", f"Risk: {risk.level} ({labels})"]
    lines.append(f"Choice: {choice}{' (edited)' if edited else ''}")
    if outcome:
        lines.append(f"Result: {outcome}")
    return "\n\n".join(lines)


def run_do(
    cfg: Config,
    request: str,
    *,
    model: str | None = None,
    shell_name: str | None = None,
    dry_run: bool = False,
    no_history: bool = False,
    transport: httpx.BaseTransport | None = None,
) -> int:
    """Propose a command for `request`, show it, and run it only if the user confirms.

    Returns the exit code: the command's own when it ran, 1 when nothing ran, 0 for --dry-run.
    """
    console = get_console()
    info = detect_shell(shell_name or str(cfg.get("do.shell") or "") or None)
    share_cwd = bool(cfg.get("do.share_cwd", True))
    _notice_once(share_cwd)
    system = system_prompt(info, os.getcwd(), str(Path.home()), share_cwd)
    result = _ask_model(cfg, request, model, system, transport)
    if result is None:
        return 1
    proposal = parse_reply(result.text)
    if proposal is None:
        console.print(Capped(Text(result.text.strip() or t("do.empty_reply"))))
        hint("  " + t("do.no_command"))
        _save(cfg, no_history, request, result, _summary("", Risk(), "", "", False, result.text))
        return 1
    command, explanation = proposal.command, proposal.explanation
    risk = assess(command, info.family, proposal.labels)
    edited = False
    while True:
        show_card(info, command, explanation, risk)
        if dry_run:
            hint("  " + t("do.dry_run"))
            _save(cfg, no_history, request, result, _summary(command, risk, "dry run", "", edited))
            return 0
        try:
            action = ask_action(risk.level == "high")
        except (KeyboardInterrupt, EOFError):
            action = None
        if action == "edit":
            try:
                new = editor.edit_text(command)
            except editor.EditorError as exc:
                error(str(exc))
                continue
            if new is None:
                hint("  " + t("do.unchanged"))
                continue
            new = new.strip()
            if not new or has_unsafe_chars(new):
                error(t("do.one_line"))
                continue
            command, edited = new, True
            explanation = ""
            risk = assess(command, info.family)
            continue
        if action != "run":
            hint("  " + t("do.cancelled"))
            _save(cfg, no_history, request, result, _summary(command, risk, "cancel", "", edited))
            return 1
        if risk.level == "high":
            try:
                word = ask_word()
            except (KeyboardInterrupt, EOFError):
                word = None
            if (word or "").strip().lower() != "run":
                hint("  " + t("do.cancelled"))
                _save(
                    cfg, no_history, request, result, _summary(command, risk, "cancel", "", edited)
                )
                return 1
        break
    outcome = shellrun.execute(command, info.name)
    line = shellrun.describe(outcome, info.name)
    style = "k.ok" if outcome.returncode == 0 else "k.err"
    console.print(Text("  " + line, style=style))
    _save(cfg, no_history, request, result, _summary(command, risk, "run", line, edited))
    return 128 - outcome.returncode if outcome.returncode < 0 else outcome.returncode

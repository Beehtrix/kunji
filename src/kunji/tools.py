"""Tools the model may call in a chat: the built-in `read_file` and `list_dir`, and the rules
that keep them inside the folders the user chose.

Nothing here talks to the network. The path rules hold even for a call the user approved, and a
call that breaks them is answered with an error without asking the user.
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kunji import attachments
from kunji.config import BUILTIN_TOOL_NAMES, Config, config_dir, data_dir
from kunji.keystore import mask, redact
from kunji.providers.base import ToolSpec

# What a tool can touch. Only `read` tools can be allowed for the whole session.
READ = "read"
WRITE = "write"
NETWORK = "network"
EXEC = "exec"
UNKNOWN = "unknown"  # MCP tools: treated as write/network, so asked about every time

MAX_RESULT_BYTES = 20_000  # one tool result sent to the model
MAX_TOTAL_RESULT_BYTES = 200_000  # all tool results of one chat, like attachments.MAX_TOTAL_BYTES
MAX_LIST_ENTRIES = 200
DEFAULT_MAX_STEPS = 8
MAX_ERROR_CHARS = 2000  # an error is cut to this (after masking) before it reaches the model

# File names that are never read, even inside the roots (matched on the lower-cased name).
DENIED_NAMES = (".env*", "*.pem", "id_rsa*")
DENIED_HOME_DIRS = (".ssh", ".aws", ".gnupg")


class ToolError(Exception):
    """A problem to report to the model as the tool's result. The message is safe to show."""


@dataclass
class ToolContext:
    roots: list[Path]
    allow_paths: list[Path] = field(default_factory=list)
    # Folders that hold kunji's own settings, keys and chats.
    private: list[Path] = field(default_factory=list)
    home: Path = field(default_factory=Path.home)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    kind: str
    run: Callable[[dict[str, Any], ToolContext], str]
    # Raises ToolError for a call that must not run (checked before any prompt, and again
    # just before running).
    check: Callable[[dict[str, Any], ToolContext], None]
    summary: Callable[[dict[str, Any]], str]
    # Short note for the step line, from the result text.
    note: Callable[[str], str] = lambda text: ""
    server: str = ""  # the MCP server a tool comes from; empty for built-in tools
    trusted: bool = False  # an MCP tool the user listed in tools.mcp.<server>.trust

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, self.schema)

    @property
    def can_always_allow(self) -> bool:
        return self.kind == READ or self.trusted


# Path rules -----------------------------------------------------------------------------
def _resolve_all(values: object, base: Path) -> list[Path]:
    out: list[Path] = []
    for raw in values if isinstance(values, list) else []:
        if not isinstance(raw, str) or not raw.strip():
            continue
        path = Path(raw).expanduser()
        try:
            out.append((path if path.is_absolute() else base / path).resolve())
        except (OSError, RuntimeError):
            continue
    return out


def make_context(cfg: Config, cwd: Path | None = None) -> ToolContext:
    base = (cwd or Path.cwd()).resolve()
    roots = _resolve_all(cfg.get("tools.roots", ["."]), base) or [base]
    allow = _resolve_all(cfg.get("tools.allow_paths", []), base)
    private = []
    for folder in (config_dir(), data_dir()):
        try:
            private.append(folder.resolve())
        except (OSError, RuntimeError):
            private.append(folder)
    return ToolContext(roots, allow, private)


def _under(path: Path, folder: Path) -> bool:
    return path == folder or path.is_relative_to(folder)


def _under_folded(path: Path, folder: Path) -> bool:
    """Like _under but ignoring case, for folders that stay private on case-insensitive disks."""
    low = [part.lower() for part in path.parts]
    base = [part.lower() for part in folder.parts]
    return low[: len(base)] == base


def _denied(path: Path, ctx: ToolContext) -> bool:
    if any(_under(path, allowed) for allowed in ctx.allow_paths):
        return False
    lowered = [part.lower() for part in path.parts]
    name = path.name.lower()
    if any(fnmatch.fnmatchcase(name, pattern) for pattern in DENIED_NAMES):
        return True
    if len(lowered) >= 2 and lowered[-2:] == [".git", "config"]:
        return True
    home_dirs = [(ctx.home / d) for d in DENIED_HOME_DIRS]
    for folder in [*home_dirs, *ctx.private]:
        try:
            if _under_folded(path, folder.resolve()):
                return True
        except (OSError, RuntimeError):
            continue
    return False


def check_path(raw: object, ctx: ToolContext) -> Path:
    """The resolved path for a model-supplied one, or ToolError. Symlinks are followed first,
    so a link inside a root that points outside it (or at a secret) is refused."""
    if not isinstance(raw, str) or not raw.strip():
        raise ToolError("The path argument is missing. Send a path as text.")
    if "\x00" in raw:
        raise ToolError("The path is not valid.")
    try:
        # `~` only; no $VARS, the model must not probe them. `~nobody/x` raises RuntimeError.
        given = Path(raw.strip()).expanduser()
        path = (given if given.is_absolute() else ctx.roots[0] / given).resolve()
    except (OSError, RuntimeError, ValueError):
        raise ToolError("The path could not be resolved.") from None
    if not any(_under(path, root) for root in ctx.roots):
        raise ToolError(
            "That path is outside the folders kunji may read (tools.roots). "
            "Use a path inside the project."
        )
    if _denied(path, ctx):
        raise ToolError(
            "That file is private (keys, credentials or kunji's own data) and is never read "
            "by tools."
        )
    return path


# Result sizing --------------------------------------------------------------------------
def truncate(text: str, limit: int = MAX_RESULT_BYTES) -> str:
    """Cut `text` so the result, marker included, is at most `limit` bytes (UTF-8)."""
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text

    def marker(shown: int) -> str:
        return f"\n[truncated, {len(data)} bytes in total, first {shown} shown]"

    room = max(0, limit - len(marker(limit).encode("utf-8")))
    return data[:room].decode("utf-8", errors="ignore") + marker(room)


def fmt_size(count: int) -> str:
    return f"{count / 1000:.1f} KB" if count >= 1000 else f"{count} B"


# Built-in tools -------------------------------------------------------------------------
def _path_arg(args: dict[str, Any]) -> object:
    return args.get("path", ".")


def _check_read_file(args: dict[str, Any], ctx: ToolContext) -> None:
    path = check_path(args.get("path"), ctx)
    try:
        found, is_file = path.exists(), path.is_file()
    except (OSError, ValueError):
        raise ToolError("The path could not be read.") from None
    if not found:
        raise ToolError("File not found.")
    if not is_file:
        raise ToolError("That is not a regular file. Use list_dir for folders.")


def _run_read_file(args: dict[str, Any], ctx: ToolContext) -> str:
    _check_read_file(args, ctx)
    path = check_path(args.get("path"), ctx)
    try:
        loaded = attachments.load_path(path)
    except attachments.AttachmentError as exc:
        raise ToolError(str(exc)) from None
    except OSError as exc:
        raise ToolError(f"Could not read the file: {exc.strerror or 'error'}") from None
    if loaded.image is not None:
        raise ToolError("That is an image. read_file reads text files only.")
    return loaded.text  # cut to the result limit by ToolSession.fit_result


def _check_list_dir(args: dict[str, Any], ctx: ToolContext) -> None:
    path = check_path(_path_arg(args), ctx)
    try:
        found, is_dir = path.exists(), path.is_dir()
    except (OSError, ValueError):
        raise ToolError("The path could not be read.") from None
    if not found:
        raise ToolError("Folder not found.")
    if not is_dir:
        raise ToolError("That is not a folder. Use read_file for files.")


def _run_list_dir(args: dict[str, Any], ctx: ToolContext) -> str:
    _check_list_dir(args, ctx)
    path = check_path(_path_arg(args), ctx)
    try:
        children = sorted(os.scandir(path), key=lambda e: (not e.is_dir(), e.name.lower()))
    except OSError as exc:
        raise ToolError(f"Could not list the folder: {exc.strerror or 'error'}") from None
    lines = []
    for entry in children:
        try:
            hidden = _denied(path / entry.name, ctx) or _denied((path / entry.name).resolve(), ctx)
        except (OSError, RuntimeError, ValueError):
            hidden = True
        if hidden:
            continue  # private files are not even listed
        lines.append(entry.name + ("/" if entry.is_dir() else ""))
    shown = lines[:MAX_LIST_ENTRIES]
    text = "\n".join(shown) if shown else "(empty)"
    if len(lines) > len(shown):
        text += f"\n[truncated, {len(lines)} entries in total, first {len(shown)} shown]"
    return text


def _note_read_file(text: str) -> str:
    return fmt_size(len(text.encode("utf-8")))


def _note_list_dir(text: str) -> str:
    if text == "(empty)":
        return "0 entries"
    count = len([line for line in text.splitlines() if not line.startswith("[truncated")])
    return f"{count} entr{'y' if count == 1 else 'ies'}"


def _summary_path(args: dict[str, Any]) -> str:
    value = args.get("path", ".")
    return value if isinstance(value, str) else repr(value)


BUILTIN_TOOLS: dict[str, Tool] = {
    "read_file": Tool(
        "read_file",
        "Read a text file on the user's computer. Returns its contents (long files are cut).",
        {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "File path"}},
            "required": ["path"],
        },
        READ,
        _run_read_file,
        _check_read_file,
        _summary_path,
        _note_read_file,
    ),
    "list_dir": Tool(
        "list_dir",
        "List the files and folders in a folder on the user's computer. Folders end with '/'.",
        {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Folder path, default '.'"}},
        },
        READ,
        _run_list_dir,
        _check_list_dir,
        _summary_path,
        _note_list_dir,
    ),
}
assert tuple(BUILTIN_TOOLS) == BUILTIN_TOOL_NAMES


# Session --------------------------------------------------------------------------------
@dataclass
class ToolRun:
    """One tool call as it happened, for the step line and `/tools show`."""

    name: str
    summary: str
    status: str  # "ok" | "error" | "denied" | "rejected" | "stopped"
    elapsed: float = 0.0
    note: str = ""
    arguments: dict[str, Any] = field(default_factory=dict)
    content: str = ""
    server: str = ""


class ToolSession:
    """The tools active in one chat, what the user allowed for it, and what has been sent."""

    def __init__(self, tools: list[Tool], ctx: ToolContext, max_steps: int = DEFAULT_MAX_STEPS):
        self.tools = {t.name: t for t in tools}
        self.ctx = ctx
        self.max_steps = max_steps
        self.always: set[str] = set()  # memory only, never saved
        self.result_bytes = 0
        self.last_runs: list[ToolRun] = []
        self.secrets: set[str] = set()  # API keys in use, masked in anything shown
        self.closers: list[Callable[[], None]] = []  # run once when the chat ends (MCP servers)

    @classmethod
    def from_config(cls, cfg: Config) -> ToolSession:
        names = cfg.get("tools.builtin", list(BUILTIN_TOOL_NAMES))
        chosen = [BUILTIN_TOOLS[n] for n in names if n in BUILTIN_TOOLS] if names else []
        steps = cfg.get("tools.max_steps", DEFAULT_MAX_STEPS)
        valid = isinstance(steps, int) and not isinstance(steps, bool) and 1 <= steps <= 25
        return cls(chosen, make_context(cfg), steps if valid else DEFAULT_MAX_STEPS)

    def close(self) -> None:
        """Stop what the tools started. Safe to call more than once."""
        closers, self.closers = self.closers, []
        for closer in closers:
            try:
                closer()
            except Exception:  # noqa: S110 (one stuck server must not keep the others running)
                pass

    def specs(self) -> list[ToolSpec]:
        return [t.spec for t in self.tools.values()]

    def allow_always(self, tool: Tool) -> None:
        if tool.can_always_allow:  # write and network tools are asked about every time
            self.always.add(tool.name)

    def is_always(self, tool: Tool) -> bool:
        return tool.can_always_allow and tool.name in self.always

    def fit_result(self, text: str) -> str:
        """`text` cut to what is left of the chat's total tool-result budget."""
        left = MAX_TOTAL_RESULT_BYTES - self.result_bytes
        if left < 200:  # too little left for even a short cut-off result
            raise ToolError(
                f"The tool results of this chat reached {MAX_TOTAL_RESULT_BYTES // 1000} KB. "
                "No more can be sent. Answer with what you have."
            )
        text = truncate(text, min(left, MAX_RESULT_BYTES))
        self.result_bytes += len(text.encode("utf-8"))
        return text


KEY_SHAPES = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|gsk_[A-Za-z0-9]{16,}|AIza[A-Za-z0-9_-]{30,}|"
    r"(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}|xox[abp]-[A-Za-z0-9-]{10,})"
)


def redact_text(text: str, secrets: Iterable[str | None] = ()) -> str:
    """Mask the given secrets and anything shaped like an API key, for display."""
    return KEY_SHAPES.sub(lambda m: mask(m.group(0)), redact(text, *secrets))


def describe_call(
    tool: Tool | None, name: str, args: dict[str, Any], secrets: Iterable[str | None] = ()
) -> str:
    """Readable arguments for the prompt and the step line, with key-like text masked."""
    text = ""
    if tool is not None:
        try:
            text = tool.summary(args)
        except Exception:  # a summary must never break the loop
            text = ""
    if not text:
        text = ", ".join(f"{k}={v!r}" for k, v in args.items())
    return redact_text(text, secrets)


def details_of(args: dict[str, Any], secrets: Iterable[str | None] = ()) -> str:
    return redact_text(json.dumps(args, indent=2, ensure_ascii=False, default=str), secrets)

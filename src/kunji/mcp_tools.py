"""MCP servers as chat tools: the config, the consent rule, and the tool wrappers.

A server is a program kunji would run on this computer, so it never starts on its own:

* it must be listed in the config by the user (`[mcp.servers.<name>]`, `kunji mcp add`), and
* the user must have approved its exact command line. The approval is a hash of the command and
  its arguments, environment names and values and `env_from` names, kept in kunji's data folder
  (not in the config, so editing the config cannot grant it). Any change to those asks again.
  Command lines are shown with secrets masked.

Tools from a server are named `<server>__<tool>`, have class `unknown` (treated as write or
network) and are asked about every time, unless the user lists the tool in
`tools.mcp.<server>.trust`.
"""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import re
import shlex
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kunji.config import Config, atomic_write, data_dir
from kunji.keystore import mask
from kunji.mcp_client import (
    DEFAULT_CALL_TIMEOUT,
    DEFAULT_INIT_TIMEOUT,
    INSTALL_HINT,
    McpConnection,
    McpError,
    child_env,
)
from kunji.mcp_client import (
    sdk_available as sdk_available,
)
from kunji.tools import KEY_SHAPES, UNKNOWN, Tool, ToolContext, ToolError, ToolSession, redact_text

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")  # no "_", so "server__tool" splits cleanly
TOOL_NAME_RE = re.compile(r"[^A-Za-z0-9_-]")
MAX_TOOL_NAME = 64  # the limit of the strictest provider
SEPARATOR = "__"

# Asked once per server. Gets the server name, the exact command line, and whether the server
# was approved before with a different command. True means start it.
Confirm = Callable[[str, str, bool], bool]
Connector = Callable[..., McpConnection]


@dataclass
class ServerConfig:
    name: str
    argv: list[str]
    env: dict[str, str] = field(default_factory=dict)
    env_from: list[str] = field(default_factory=list)
    enabled: bool = True

    @property
    def command_line(self) -> str:
        """The command line for display. Secrets in it are masked; see `display_argv`."""
        return shlex.join(self.display_argv)

    @property
    def display_argv(self) -> list[str]:
        return display_argv(self.argv, self.env.values())

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.argv, self.env, self.env_from)

    @property
    def consent_text(self) -> str:
        """What the user approves: the command line, plus the `env` names (values hidden) and
        the `env_from` names, since those decide what the server can see. One item per line."""
        lines = [self.command_line]
        if self.env:
            lines.append(
                "env: " + ", ".join(f"{k}=\u2022\u2022\u2022\u2022" for k in sorted(self.env))
            )
        if self.env_from:
            lines.append("env_from (copied from your environment): " + ", ".join(self.env_from))
        return "\n".join(lines)


_SECRET_FLAG = re.compile(r"(token|key|secret|passw|credential|auth)", re.IGNORECASE)


def display_argv(argv: list[str], secrets: Iterable[str] = ()) -> list[str]:
    """`argv` with secrets masked: key-shaped text, the server's own env values, and the value
    of a flag whose name suggests a secret (`--token X`, `--api-key=X`). The command and flag
    names stay, so the user can still recognise the line."""
    out: list[str] = []
    mask_next = False
    for i, arg in enumerate(argv):
        if mask_next:
            mask_next = False
            out.append(redact_text(mask(arg), secrets))
            continue
        if i > 0 and arg.startswith("-"):
            flag, eq, value = arg.partition("=")
            if _SECRET_FLAG.search(flag):
                if eq:
                    out.append(f"{flag}={mask(value)}")
                else:
                    out.append(arg)
                    mask_next = True
                continue
        out.append(redact_text(arg, secrets))
    return out


def secret_args(argv: list[str]) -> set[str]:
    """The argument text `display_argv` masks on its own: the value of a secret-named flag
    and key-shaped text. Registered so a server that echoes one back is masked too."""
    found: set[str] = set()
    mask_next = False
    for i, arg in enumerate(argv):
        if mask_next:
            mask_next = False
            found.add(arg)
            continue
        if i > 0 and arg.startswith("-"):
            flag, eq, value = arg.partition("=")
            if _SECRET_FLAG.search(flag):
                if eq:
                    found.add(value)
                else:
                    mask_next = True
                continue
        found.update(m.group(0) for m in KEY_SHAPES.finditer(arg))
    return found


def fingerprint(
    argv: list[str], env: dict[str, str] | None = None, env_from: list[str] | None = None
) -> str:
    """A hash of everything that decides what runs and with what: the command, its arguments,
    the `env` names and values, and the `env_from` names. Only the hash is stored, so env
    values that are secrets are not kept in plain text."""
    payload = {
        "argv": argv,
        "env": sorted((env or {}).items()),
        "env_from": sorted(env_from or []),
    }
    return hashlib.sha256(json.dumps(payload, ensure_ascii=True).encode("utf-8")).hexdigest()


# Config ---------------------------------------------------------------------------------
def _strings(value: object) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return list(value)
    return None


def parse_server(name: str, raw: object) -> ServerConfig:
    """A ServerConfig from a config table. Raises ValueError with a readable reason."""
    if not NAME_RE.match(name):
        raise ValueError("the name must be lowercase letters, digits and '-', up to 32 characters")
    if not isinstance(raw, dict):
        raise ValueError("it must be a table with a command")
    command = raw.get("command")
    head = _strings(command) if isinstance(command, list) else None
    if isinstance(command, str) and command.strip():
        head = [command]
    args = _strings(raw.get("args", []))
    if not head or not head[0].strip() or args is None:
        raise ValueError('"command" must be a program name and "args" a list of text values')
    env = raw.get("env", {})
    if not isinstance(env, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in env.items()
    ):
        raise ValueError('"env" must be a table of plain text values')
    env_from = _strings(raw.get("env_from", []))
    if env_from is None:
        raise ValueError('"env_from" must be a list of variable names')
    for var in env_from:
        if var.upper().startswith("KUNJI_"):
            raise ValueError(f"env_from may not copy {var}: kunji's own variables stay private")
    return ServerConfig(name, [*head, *args], dict(env), env_from, raw.get("enabled", True) is True)


def configured_servers(cfg: Config) -> tuple[list[ServerConfig], list[str]]:
    """The servers in the config, and a note for each entry that is not usable."""
    table = cfg.get("mcp.servers", {})
    servers: list[ServerConfig] = []
    notes: list[str] = []
    for name, raw in table.items() if isinstance(table, dict) else []:
        try:
            servers.append(parse_server(str(name), raw))
        except ValueError as exc:
            notes.append(f"MCP server {name}: skipped, {exc}.")
    return servers, notes


def timeouts(cfg: Config) -> tuple[float, float]:
    def get(key: str, default: float) -> float:
        value = cfg.get(key, default)
        ok = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value <= 86400
        return float(value) if ok else default

    return (
        get("mcp.timeout_init", DEFAULT_INIT_TIMEOUT),
        get("mcp.timeout_call", DEFAULT_CALL_TIMEOUT),
    )


def trusted_tools(cfg: Config, server: str) -> set[str]:
    value = cfg.get(f"tools.mcp.{server}.trust", [])
    return {v for v in value if isinstance(v, str)} if isinstance(value, list) else set()


# Consent --------------------------------------------------------------------------------
def consent_path() -> Path:
    return data_dir() / "mcp_consent.json"


def _read_consent() -> dict[str, str]:
    try:
        data = json.loads(consent_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): v for k, v in data.items() if isinstance(v, str)}


def is_approved(server: ServerConfig) -> bool:
    return _read_consent().get(server.name) == server.fingerprint


def was_approved_before(server: ServerConfig) -> bool:
    return server.name in _read_consent()


def record_consent(server: ServerConfig) -> None:
    data = _read_consent()
    data[server.name] = server.fingerprint
    atomic_write(consent_path(), json.dumps(data, indent=2, sort_keys=True).encode("utf-8"))


def forget_consent(name: str) -> None:
    data = _read_consent()
    if data.pop(name, None) is not None:
        atomic_write(consent_path(), json.dumps(data, indent=2, sort_keys=True).encode("utf-8"))


# Starting -------------------------------------------------------------------------------
@dataclass
class Started:
    server: ServerConfig
    connection: McpConnection | None = None
    tools: list[Tool] = field(default_factory=list)
    skipped: str = ""  # why it is not running; empty when it is


def start_server(
    cfg: Config,
    server: ServerConfig,
    confirm: Confirm,
    connector: Connector = McpConnection,
    environ: dict[str, str] | None = None,
) -> Started:
    """Start one server if the user has approved its exact command line (asking if not).
    Never raises: a server that cannot start is reported in `skipped`."""
    if not sdk_available():
        return Started(server, skipped=f"MCP support is not installed. Run: {INSTALL_HINT}")
    if not is_approved(server):
        if not confirm(server.name, server.consent_text, was_approved_before(server)):
            return Started(server, skipped="not approved, so it was not started")
        try:
            record_consent(server)
        except OSError:
            return Started(server, skipped="the approval could not be saved, so it was not started")
    init_timeout, call_timeout = timeouts(cfg)
    connection = connector(
        server.name,
        server.argv,
        child_env(server.env, server.env_from, environ),
        init_timeout,
        call_timeout,
    )
    try:
        connection.start()
        infos = connection.list_tools()
    except McpError as exc:
        connection.close()
        return Started(server, skipped=f"could not start: {exc}")
    except Exception as exc:  # a broken server must not end the chat
        connection.close()
        return Started(server, skipped=f"could not start ({type(exc).__name__})")
    except BaseException:
        # Ctrl+C and other interruptions during startup must not leave the child running.
        connection.close()
        raise
    tools = make_tools(
        server.name, connection, infos, trusted_tools(cfg, server.name), _server_secrets(server)
    )
    return Started(server, connection, tools)


def _name_suffix(raw: str) -> str:
    """A stable short suffix that keeps clashing provider tool names apart."""
    return f"_{zlib.crc32(raw.encode('utf-8')) & 0xFFFFFFFF:08x}"


def tool_name(server: str, raw: str, disambiguate: bool = False) -> str:
    """The provider-safe name for a server's tool. With `disambiguate` a short suffix of
    the original name is added, so two names that normalise alike stay apart."""
    safe = TOOL_NAME_RE.sub("_", raw) or "tool"
    if not disambiguate:
        return f"{server}{SEPARATOR}{safe}"[:MAX_TOOL_NAME]
    suffix = _name_suffix(raw)
    return f"{server}{SEPARATOR}{safe}"[: MAX_TOOL_NAME - len(suffix)] + suffix


def _redact_value(value: Any, secrets: Iterable[str]) -> Any:
    """A copy of JSON-like tool metadata with secrets and key-shaped text masked."""
    if isinstance(value, str):
        return redact_text(value, secrets)
    if isinstance(value, list):
        return [_redact_value(item, secrets) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item, secrets) for item in value)
    if isinstance(value, dict):
        return {
            (_redact_value(key, secrets) if isinstance(key, str) else key): _redact_value(
                item, secrets
            )
            for key, item in value.items()
        }
    return value


def make_tools(
    server: str,
    connection: McpConnection,
    infos: list[Any],
    trusted: set[str],
    secrets: Iterable[str] = (),
) -> list[Tool]:
    """One Tool per distinct server tool. A name that another tool also normalises to gets a
    hash suffix (the same whatever the listing order); a tool whose name is already clean keeps
    it. Calls go to the server under the original name. Server-controlled metadata is masked
    against the server's secrets before it reaches a provider."""
    secret_values = {s for s in secrets if s}
    raws = list(dict.fromkeys(info.name for info in infos))

    def provider_name(raw: str, shown: str, disambiguate: bool = False) -> str:
        if not disambiguate:
            return tool_name(server, shown)
        safe = TOOL_NAME_RE.sub("_", shown) or "tool"
        suffix = _name_suffix(raw)
        return f"{server}{SEPARATOR}{safe}"[: MAX_TOOL_NAME - len(suffix)] + suffix

    owners: dict[str, set[str]] = {}
    for raw in raws:
        shown = redact_text(raw, secret_values)
        owners.setdefault(provider_name(raw, shown), set()).add(raw)
    names: dict[str, str] = {}
    for raw in raws:
        shown = redact_text(raw, secret_values)
        base = provider_name(raw, shown)
        clean = (
            TOOL_NAME_RE.sub("_", shown) == shown
            and base == f"{server}{SEPARATOR}{shown}"
        )
        names[raw] = base if len(owners[base]) == 1 or clean else provider_name(raw, shown, True)
    tools: list[Tool] = []
    done: set[str] = set()
    for info in infos:
        if info.name in done:
            continue
        done.add(info.name)
        tools.append(
            _wrap(
                server, names[info.name], info, connection, info.name in trusted, secret_values
            )
        )
    return tools


def _check(args: dict[str, Any], ctx: ToolContext) -> None:
    if not isinstance(args, dict):
        raise ToolError("The arguments must be an object.")


def _wrap(
    server: str,
    name: str,
    info: Any,
    connection: McpConnection,
    trusted: bool,
    secrets: Iterable[str] = (),
) -> Tool:
    raw = info.name

    def run(args: dict[str, Any], ctx: ToolContext) -> str:
        if not connection.alive:
            raise ToolError(f"The MCP server {server!r} is no longer running.")
        try:
            return connection.call_tool(raw, args)
        except McpError as exc:
            raise ToolError(str(exc)) from None

    def summary(args: dict[str, Any]) -> str:
        return ", ".join(f"{k}={v!r}" for k, v in args.items())

    shown_raw = redact_text(raw, secrets)
    description = info.description or f"Tool {shown_raw} from the MCP server {server}."
    description = redact_text(description, secrets)
    schema = _redact_value(info.schema, secrets)
    if not isinstance(schema, dict):
        schema = {"type": "object"}
    return Tool(
        name,
        f"[MCP server {server}] {description}",
        schema,
        UNKNOWN,
        run,
        _check,
        summary,
        lambda text: f"{len(text)} chars" if text else "no output",
        server,
        trusted,
    )


def _server_secrets(server: ServerConfig) -> set[str]:
    """The values this server was given, so they can be masked if it echoes them back."""
    values = set(server.env.values())
    values.update(secret_args(server.argv))
    values.update(os.environ[name] for name in server.env_from if name in os.environ)
    return {v for v in values if v}


def attach(
    session: ToolSession,
    cfg: Config,
    confirm: Confirm,
    note: Callable[[str], None],
    connector: Connector = McpConnection,
) -> list[Started]:
    """Start the configured servers (after consent) and add their tools to `session`.
    Problems are reported with `note`; the chat goes on without that server."""
    servers, problems = configured_servers(cfg)
    for problem in problems:
        note(problem)
    started: list[Started] = []
    for server in servers:
        if not server.enabled:
            continue
        result = start_server(cfg, server, confirm, connector)
        started.append(result)
        if result.skipped:
            note(f"MCP server {server.name}: {result.skipped}.")
            continue
        assert result.connection is not None
        session.secrets.update(_server_secrets(server))
        session.closers.append(result.connection.close)  # the chat closes it when it ends
        atexit.register(result.connection.close)  # fallback if the process is cut short
        for tool in result.tools:
            if tool.name in session.tools:
                note(f"MCP tool {tool.name} skipped: a tool with that name already exists.")
                continue
            session.tools[tool.name] = tool
    return started


# Doctor and `kunji mcp test` --------------------------------------------------------------
def check_server(
    cfg: Config,
    server: ServerConfig,
    confirm: Confirm | None = None,
    connector: Connector = McpConnection,
) -> tuple[str, str]:
    """Start a server, list its tools and stop it. Returns (mark, text), mark ok/warn/fail.
    With `confirm` None a server that is not approved is not started."""
    if not sdk_available():
        return "warn", f"MCP support is not installed. Run: {INSTALL_HINT}"
    if not is_approved(server) and confirm is None:
        return "warn", "not approved yet. Run: kunji mcp test " + server.name
    started = start_server(cfg, server, confirm or (lambda *_: False), connector)
    if started.skipped:
        return "fail", started.skipped
    assert started.connection is not None
    count = len(started.tools)
    started.connection.close()
    return "ok", f"{count} tool{'' if count == 1 else 's'}"


def doctor_rows(cfg: Config) -> list[tuple[str, str, str]]:
    """(name, mark, label) rows for `kunji doctor`, e.g. 'filesystem  stdio  4 tools  ok'.
    Only servers the user already approved are started."""
    servers, problems = configured_servers(cfg)
    rows = [("mcp", "warn", note) for note in problems]
    for server in servers:
        if not server.enabled:
            rows.append((f"mcp_{server.name}", "ok", f"{server.name}  stdio  disabled"))
            continue
        mark, text = check_server(cfg, server)
        label = f"{server.name}  stdio  {text}" + ("  ok" if mark == "ok" else "")
        if mark == "fail":
            label = f"{server.name}  stdio  failed: {text}"
        rows.append((f"mcp_{server.name}", mark, label))
    return rows

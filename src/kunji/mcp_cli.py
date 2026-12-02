"""`kunji mcp add / list / remove / test`. Kept out of cli.py, which only mounts `mcp_app`."""

from __future__ import annotations

import json
from typing import Annotated

import typer

from kunji import mcp_tools
from kunji.config import Config, ConfigError
from kunji.mcp_client import INSTALL_HINT
from kunji.ui import Column, ResponsiveTable, error, get_console, hint, success, warn

mcp_app = typer.Typer(
    help="MCP servers whose tools the model can use in chat.", no_args_is_help=True
)


def _load() -> Config:
    try:
        return Config.load()
    except ConfigError as exc:
        error(str(exc))
        raise typer.Exit(1) from None


def _ask(name: str, command_line: str, changed: bool) -> bool:
    why = "its command changed since you approved it" if changed else "it has not run before"
    warn(f"MCP server {name} wants to start ({why}).")
    for line in command_line.splitlines():
        get_console().print(f"    {line}", markup=False, highlight=False, soft_wrap=True)
    hint("    This runs a program on your computer, with your permissions.")
    try:
        return typer.confirm(f"Start {name}?", default=False)
    except (typer.Abort, EOFError):
        return False


@mcp_app.command("add")
def mcp_add(
    name: Annotated[str, typer.Argument(help="Short name, e.g. filesystem")],
    command: Annotated[
        list[str],
        typer.Argument(help="The program and its arguments, after --. Never run through a shell."),
    ],
    env: Annotated[
        list[str], typer.Option("--env", help="NAME=value passed to the server (plain text).")
    ] = [],  # noqa: B006
    env_from: Annotated[
        list[str],
        typer.Option("--env-from", help="Copy this variable from your environment (not stored)."),
    ] = [],  # noqa: B006
) -> None:
    """Add a stdio server: kunji mcp add NAME -- COMMAND [ARGS...]"""
    cfg = _load()
    plain: dict[str, str] = {}
    for item in env:
        key, sep, value = item.partition("=")
        if not sep or not key:
            error(f"--env needs NAME=value (got {key or item!r}).")
            raise typer.Exit(2)
        plain[key] = value
    raw = {"command": command[0], "args": command[1:], "env": plain, "env_from": env_from}
    try:
        server = mcp_tools.parse_server(name, {**raw, "enabled": True})
    except ValueError as exc:
        error(f"Cannot add {name}: {exc}.")
        raise typer.Exit(2) from None
    if isinstance(cfg.get(f"mcp.servers.{name}"), dict):
        error(f"A server named {name} already exists. Remove it first: kunji mcp remove {name}")
        raise typer.Exit(2)
    cfg.set(f"mcp.servers.{name}", {**raw, "enabled": True})
    cfg.save()
    success(f"Added {name}", f"next: kunji mcp test {name}")
    hint(f"  It will not start until you approve this command line: {server.command_line}")
    if not mcp_tools.sdk_available():
        hint(f"  MCP support is not installed yet. Run: {INSTALL_HINT}")


@mcp_app.command("list")
def mcp_list(
    as_json: Annotated[bool, typer.Option("--json", help="Print JSON for scripts.")] = False,
) -> None:
    """Show the configured servers. Nothing is started."""
    cfg = _load()
    servers, problems = mcp_tools.configured_servers(cfg)
    if as_json:
        print(
            json.dumps(
                [
                    {
                        "name": s.name,
                        "command": s.display_argv,
                        "enabled": s.enabled,
                        "approved": mcp_tools.is_approved(s),
                    }
                    for s in servers
                ],
                indent=2,
            )
        )
        return
    for problem in problems:
        warn(problem)
    if not servers:
        hint("  No MCP servers. Add one with: kunji mcp add <name> -- <command> [args]")
        return
    rows = [
        [
            s.name,
            s.command_line,
            ("approved" if mcp_tools.is_approved(s) else "not approved")
            + ("" if s.enabled else ", disabled"),
        ]
        for s in servers
    ]
    get_console().print(
        ResponsiveTable(
            [
                Column("Server", min_width=6),
                Column("Command", min_width=12, ratio=1),
                Column("State", priority=2, min_width=8),
            ],
            rows,
            title="MCP servers",
            compact=True,
        )
    )


@mcp_app.command("remove")
def mcp_remove(name: Annotated[str, typer.Argument(help="Server name")]) -> None:
    """Remove a server, its approval and its trusted tools."""
    cfg = _load()
    if not cfg.unset(f"mcp.servers.{name}"):
        error(f"No MCP server named {name}.")
        raise typer.Exit(1)
    cfg.unset(f"tools.mcp.{name}")
    cfg.save()
    mcp_tools.forget_consent(name)
    success(f"Removed {name}")


@mcp_app.command("test")
def mcp_test(name: Annotated[str, typer.Argument(help="Server name")]) -> None:
    """Start a server, list its tools and stop it. Asks first if you have not approved it."""
    cfg = _load()
    servers, _ = mcp_tools.configured_servers(cfg)
    server = next((s for s in servers if s.name == name), None)
    if server is None:
        error(f"No usable MCP server named {name}. See: kunji mcp list")
        raise typer.Exit(1)
    if not mcp_tools.sdk_available():
        error("MCP support is not installed.", f"Run: {INSTALL_HINT}")
        raise typer.Exit(1)
    started = mcp_tools.start_server(cfg, server, _ask)
    if started.skipped:
        error(f"{name}: {started.skipped}")
        raise typer.Exit(1)
    assert started.connection is not None
    try:
        success(f"{name}  stdio  {len(started.tools)} tools  ok")
        for tool in started.tools:
            get_console().print(f"    {tool.name}", markup=False, highlight=False)
    finally:
        started.connection.close()

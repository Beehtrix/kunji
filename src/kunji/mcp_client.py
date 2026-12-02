"""A small blocking client for MCP servers that speak JSON-RPC over stdio.

The official `mcp` SDK does the protocol. It is an optional extra (`pip install "kunji[mcp]"`) and
is imported only when a server is started, so kunji works the same without it. The SDK is async;
the chat is not. One background thread per server runs its own event loop and the methods here
block the caller, so no async code leaks into the chat.

This module never decides whether a server may start. `mcp_tools` asks the user first.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Any, TextIO

from kunji.keystore import redact

INSTALL_HINT = 'pip install "kunji[mcp]"'
DEFAULT_INIT_TIMEOUT = 30.0
DEFAULT_CALL_TIMEOUT = 60.0
MAX_TOOL_PAGES = 20  # pages of tools/list followed before the rest is ignored
STDERR_TAIL_BYTES = 2048  # how much of a server's stderr is ever read back
MAX_ERROR_CHARS = 2000  # a server-reported error is cut to this before it reaches the model

# The only variables a server inherits from kunji's environment, besides what the user lists in
# `env` and `env_from`. API keys (KUNJI_*_API_KEY) are never among them.
BASE_ENV = ("PATH", "HOME")
WINDOWS_ENV = ("USERPROFILE", "SYSTEMROOT", "TEMP", "TMP")


class McpError(Exception):
    """A problem to show the user or the model. The message is safe to show."""


class McpMissing(McpError):
    def __init__(self) -> None:
        super().__init__(f"MCP support is not installed. Install it with: {INSTALL_HINT}")


def sdk_available() -> bool:
    try:
        return importlib.util.find_spec("mcp") is not None
    except (ImportError, ValueError):
        return False


def child_env(
    env: dict[str, str], env_from: list[str], environ: dict[str, str] | None = None
) -> dict[str, str]:
    """The complete environment for a server process. Nothing else is inherited."""
    source = os.environ if environ is None else environ
    names = BASE_ENV + (WINDOWS_ENV if sys.platform == "win32" else ())
    out = {name: source[name] for name in names if name in source}
    for name in env_from:
        if name in source:
            out[name] = source[name]
    out.update(env)
    return out


@dataclass
class McpToolInfo:
    name: str
    description: str
    schema: dict[str, Any] = field(default_factory=dict)


def _schema_of(tool: Any) -> dict[str, Any]:
    schema = getattr(tool, "inputSchema", None) or getattr(tool, "input_schema", None)
    return dict(schema) if isinstance(schema, dict) and schema else {"type": "object"}


def _text_of(result: Any) -> tuple[str, bool]:
    """The text of a tool result and whether the server marked it as an error."""
    parts: list[str] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        kind = getattr(block, "type", "content")
        parts.append(text if isinstance(text, str) else f"[{kind} content not shown]")
    if not parts:
        structured = getattr(result, "structuredContent", None) or getattr(
            result, "structured_content", None
        )
        if structured:
            parts.append(str(structured))
    is_error = bool(getattr(result, "isError", False) or getattr(result, "is_error", False))
    return "\n".join(parts), is_error


class McpConnection:
    """One running server. `start()` spawns it; `close()` ends it. Not reusable after close."""

    def __init__(
        self,
        name: str,
        argv: list[str],
        env: dict[str, str],
        init_timeout: float = DEFAULT_INIT_TIMEOUT,
        call_timeout: float = DEFAULT_CALL_TIMEOUT,
    ):
        self.name = name
        self.argv = argv
        self.env = env
        self.init_timeout = init_timeout
        self.call_timeout = call_timeout
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._stop: asyncio.Event | None = None
        self._session: Any = None
        self._error: str = ""
        self._stderr: TextIO | None = None
        self._tools: list[McpToolInfo] | None = None

    # Start and stop --------------------------------------------------------------------
    def start(self) -> None:
        """Spawn the server and run the MCP handshake. Raises McpError if that fails."""
        if not sdk_available():
            raise McpMissing()
        self._stderr = tempfile.TemporaryFile(  # noqa: SIM115 (closed in close())
            "w+", encoding="utf-8", errors="replace"
        )
        self._thread = threading.Thread(
            target=lambda: asyncio.run(self._main()), name=f"mcp-{self.name}", daemon=True
        )
        self._thread.start()
        if not self._ready.wait(self.init_timeout + 5) or self._error or self._session is None:
            reason = self._error or f"no answer within {self.init_timeout:g} s"
            message = self._with_stderr(reason)
            self.close()
            raise McpError(message)

    def _with_stderr(self, reason: str) -> str:
        tail = ""
        if self._stderr is not None:
            try:
                self._stderr.flush()
                size = self._stderr.seek(0, os.SEEK_END)
                self._stderr.seek(max(0, size - STDERR_TAIL_BYTES))
                tail = " ".join(self._stderr.read()[-300:].split())
            except (OSError, ValueError):
                tail = ""
        secrets = [v for v in self.env.values() if len(v) >= 8]
        text = redact(f"{reason} ({tail})" if tail else reason, *secrets)
        return text[:500]

    async def _main(self) -> None:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        params = StdioServerParameters(command=self.argv[0], args=self.argv[1:], env=self.env)
        try:
            async with (
                stdio_client(params, errlog=self._stderr or sys.stderr) as (read, write),
                ClientSession(read, write) as session,
            ):
                await asyncio.wait_for(session.initialize(), self.init_timeout)
                self._session = session
                self._ready.set()
                await self._stop.wait()
        except BaseException as exc:  # includes ExceptionGroup from the SDK's task groups
            if not self._error:
                self._error = _describe(exc)
        finally:
            self._session = None
            self._ready.set()

    def close(self) -> None:
        loop, stop = self._loop, self._stop
        if loop is not None and stop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(stop.set)
            except RuntimeError:
                pass
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
        if self._stderr is not None:
            try:
                self._stderr.close()
            except OSError:
                pass
            self._stderr = None

    @property
    def alive(self) -> bool:
        return self._session is not None and self._thread is not None and self._thread.is_alive()

    # Requests --------------------------------------------------------------------------
    def _run(self, make: Any, timeout: float) -> Any:
        loop = self._loop
        if not self.alive or loop is None:
            raise McpError(f"The MCP server {self.name!r} is not running.")
        future = asyncio.run_coroutine_threadsafe(asyncio.wait_for(make(), timeout), loop)
        try:
            return future.result(timeout + 5)
        except KeyboardInterrupt:
            future.cancel()
            raise
        except TimeoutError:
            future.cancel()
            raise McpError(
                f"The MCP server {self.name!r} did not answer within {timeout:g} s."
            ) from None
        except McpError:
            raise
        except Exception as exc:
            if not self.alive:
                raise McpError(f"The MCP server {self.name!r} stopped running.") from None
            raise McpError(self._with_stderr(_describe(exc))) from None

    def list_tools(self) -> list[McpToolInfo]:
        """The server's tools. Fetched once; later calls return the same list."""
        if self._tools is None:
            from mcp.types import PaginatedRequestParams

            async def fetch(cursor: str | None) -> Any:
                if cursor is None:
                    return await self._session.list_tools()
                return await self._session.list_tools(params=PaginatedRequestParams(cursor=cursor))

            tools: list[McpToolInfo] = []
            cursor: str | None = None
            for _ in range(MAX_TOOL_PAGES):
                result = self._run(lambda c=cursor: fetch(c), self.init_timeout)
                tools.extend(
                    McpToolInfo(
                        str(t.name), str(getattr(t, "description", None) or ""), _schema_of(t)
                    )
                    for t in getattr(result, "tools", [])
                )
                cursor = getattr(result, "next_cursor", None) or getattr(result, "nextCursor", None)
                if not cursor:
                    break
            self._tools = tools
        return list(self._tools)

    def call_tool(self, name: str, args: dict[str, Any], timeout: float | None = None) -> str:
        """Run one tool and return its text. Raises McpError if it fails or times out."""

        async def call() -> Any:
            return await self._session.call_tool(name, args)

        result = self._run(call, timeout or self.call_timeout)
        text, is_error = _text_of(result)
        if is_error:
            raise McpError(text[:MAX_ERROR_CHARS] or "The tool reported an error.")
        return text


def _describe(exc: BaseException) -> str:
    """One line for an exception, unwrapping the groups the SDK's task groups raise."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    if isinstance(exc, FileNotFoundError):
        return "the command was not found"
    if isinstance(exc, PermissionError):
        return "the command is not allowed to run"
    if isinstance(exc, TimeoutError):
        return "timed out"
    text = " ".join(str(exc).split())
    return f"{type(exc).__name__}: {text}"[:200] if text else type(exc).__name__

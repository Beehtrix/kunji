"""Run a shell command the user confirmed. `execute` is the only place kunji starts one.

Output, errors and input go straight to the terminal (nothing is captured or buffered), so
colours, progress bars and "continue? y/n" questions work as usual.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass

from kunji.i18n import t

POWERSHELLS = ("pwsh", "powershell")
NOT_FOUND = (127, 9009)
_KEY_NAME = re.compile(r"_API_KEY$", re.IGNORECASE)


@dataclass
class RunResult:
    returncode: int
    seconds: float
    error: str = ""


def build_argv(shell_name: str, command: str) -> list[str]:
    """The argv that runs `command` in the shell named `shell_name`. Never uses shell=True."""
    name = shell_name.lower().removesuffix(".exe")
    if name in POWERSHELLS:
        return [shell_name, "-NoProfile", "-Command", command]
    if name == "cmd":
        return [shell_name, "/d", "/s", "/c", command]
    return [shell_name, "-c", command]


def child_env(env: Mapping[str, str]) -> dict[str, str]:
    """The environment for the command: everything except API keys."""
    from kunji.providers import BUILTIN

    secret = {name for spec in BUILTIN.values() for name in spec.env_vars}
    return {k: v for k, v in env.items() if k not in secret and not _KEY_NAME.search(k)}


def execute_argv(argv: list[str], env: Mapping[str, str] | None = None) -> RunResult:
    """Start `argv` and wait for it. Ctrl+C reaches the child too; we wait for it to finish."""
    started = time.monotonic()
    try:
        proc = subprocess.Popen(argv, env=dict(env) if env is not None else child_env(os.environ))
    except OSError as exc:
        return RunResult(127, time.monotonic() - started, str(exc))
    while True:
        try:
            code = proc.wait()
            break
        except KeyboardInterrupt:
            continue
    return RunResult(code, time.monotonic() - started)


def execute(command: str, shell_name: str) -> RunResult:
    """Run `command` exactly as given in the named shell."""
    return execute_argv(build_argv(shell_name, command))


def describe(result: RunResult, shell_name: str) -> str:
    """One line for the end of a run, e.g. 'exit 0 in 1.4 s'."""
    seconds = f"{result.seconds:.1f} s"
    if result.error:
        return t("do.run.not_started", shell=shell_name, error=result.error)
    if result.returncode < 0:
        number = -result.returncode
        try:
            sig = signal.Signals(number).name
        except ValueError:
            sig = str(number)
        return t("do.run.signal", signal=f"{number} ({sig})", seconds=seconds)
    line = f"exit {result.returncode} in {seconds}"
    if result.returncode in NOT_FOUND:
        line += ". " + t("do.run.not_found", shell=shell_name)
    return line

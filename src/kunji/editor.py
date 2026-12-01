"""Edit text in the user's external editor (used by /edit)."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


class EditorError(Exception):
    """The editor could not be found or run."""


def editor_command() -> list[str]:
    """Return the editor as an argv list: $VISUAL, then $EDITOR, then a platform default.

    The variables may hold arguments (``code --wait``). They are split, never run through a shell.
    """
    windows = sys.platform == "win32"
    for var in ("VISUAL", "EDITOR"):
        value = os.environ.get(var, "").strip()
        if not value:
            continue
        try:
            if windows:
                # Non-POSIX splitting keeps backslashes in paths; quotes are stripped by hand.
                parts = [p.strip('"') for p in shlex.split(value, posix=False)]
            else:
                parts = shlex.split(value)
        except ValueError as exc:
            raise EditorError(f"${var} is not valid: {exc}") from exc
        if parts:
            return parts
    if windows:
        return ["notepad"]
    for name in ("nano", "vi"):
        if shutil.which(name):
            return [name]
    raise EditorError("No editor found. Set $EDITOR, for example: export EDITOR=nano")


def edit_text(text: str) -> str | None:
    """Open ``text`` in the editor and return the edited text.

    Returns None when the file is unchanged or empty after editing. Raises EditorError when the
    editor is missing or exits with an error.
    """
    cmd = editor_command()
    # A private 0700 directory keeps the draft unreadable to other users even if the editor
    # saves by rename and recreates the file with the default umask.
    tmpdir = tempfile.mkdtemp(prefix="kunji-edit-")
    path = Path(tmpdir) / "message.md"
    name = str(path)
    try:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        try:
            proc = subprocess.run([*cmd, name], check=False)
        except FileNotFoundError as exc:
            raise EditorError(f"Editor not found: {cmd[0]}") from exc
        except OSError as exc:
            raise EditorError(f"Could not run {cmd[0]}: {exc}") from exc
        if proc.returncode != 0:
            raise EditorError(f"{cmd[0]} exited with code {proc.returncode}")
        try:
            edited = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise EditorError(f"Could not read the edited file: {exc}") from exc
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    edited = edited.replace("\r\n", "\n")
    if not edited.strip() or edited.rstrip("\n") == text.rstrip("\n"):
        return None
    return edited.rstrip("\n")

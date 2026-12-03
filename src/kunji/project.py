"""Project instructions: a KUNJI.md (or AGENTS.md) file added to the system prompt.

`find()` starts in the current folder and walks up to the git root, taking the first folder that
has a KUNJI.md, or else an AGENTS.md. It never reads anything outside the git root: without a git
root only the current folder is checked, and a file that is a link pointing outside the root is
ignored. Files over `MAX_BYTES` are cut and flagged so the caller can warn.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from kunji.config import Config
from kunji.providers.base import estimate_tokens

MAX_BYTES = 32 * 1024
FILE_NAMES = ("KUNJI.md", "AGENTS.md")


@dataclass(frozen=True)
class ProjectFile:
    path: Path
    name: str
    text: str
    size: int  # bytes on disk, before any cut
    truncated: bool

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)


def git_root(start: Path) -> Path | None:
    """The nearest folder at or above `start` that holds a `.git` (folder or file)."""
    for folder in (start, *start.parents):
        if (folder / ".git").exists():
            return folder
    return None


def _read(path: Path, root: Path) -> ProjectFile | None:
    try:
        real = path.resolve()
        if not real.is_relative_to(root) or not real.is_file():
            return None  # a link out of the repo, or not a plain file
        with real.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
        size = real.stat().st_size
    except OSError:
        return None
    truncated = len(data) > MAX_BYTES
    text = data[:MAX_BYTES].decode("utf-8", errors="replace").replace("\r\n", "\n").strip()
    if not text:
        return None
    return ProjectFile(path=path, name=path.name, text=text, size=size, truncated=truncated)


def find(start: Path | None = None) -> ProjectFile | None:
    """The project file that applies to `start` (default: the current folder), if any."""
    try:
        here = (start or Path.cwd()).resolve()
    except OSError:
        return None
    root = git_root(here)
    folders = [here]
    if root is not None:
        folders = [f for f in (here, *here.parents) if f == root or root in f.parents]
    for folder in folders:
        for name in FILE_NAMES:
            found = _read(folder / name, root or here)
            if found is not None:
                return found
    return None


def load(cfg: Config, no_project: bool = False) -> ProjectFile | None:
    """The project file for this folder, unless --no-project or chat.project_file = false."""
    if no_project or not cfg.get("chat.project_file", True):
        return None
    return find()


def with_project(system: str, project: ProjectFile | None) -> str:
    """The system prompt to send: your own prompt first, then the project's instructions."""
    if project is None:
        return system
    block = f"Project instructions ({project.name}):\n\n{project.text}"
    return f"{system}\n\n{block}" if system else block

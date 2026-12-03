"""Project instructions: a `KUNJI.md` (or `AGENTS.md`) in the current folder or a parent.

`find()` walks up from the current folder to the git root (the folder that contains `.git`) and
returns the nearest instructions file. It never looks above the git root, and a file that is a
link pointing outside it is ignored. Without a git root only the current folder is searched.
The text is capped at `MAX_BYTES`; a longer file is cut and `Project.truncated` is set.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from kunji.i18n import t
from kunji.providers.base import estimate_tokens

NAMES = ("KUNJI.md", "AGENTS.md")  # KUNJI.md wins when a folder has both
MAX_BYTES = 32 * 1024


@dataclass(frozen=True)
class Project:
    path: Path
    text: str
    truncated: bool = False

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)


def git_root(start: Path) -> Path | None:
    for folder in (start, *start.parents):
        if (folder / ".git").exists():
            return folder
    return None


def _read(path: Path) -> tuple[str, bool] | None:
    """Up to MAX_BYTES of the file as text, and whether more was left out; None if unreadable."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_BYTES + 1)
    except OSError:
        return None
    cut = len(raw) > MAX_BYTES
    text = raw[:MAX_BYTES].decode("utf-8", errors="ignore")
    return text.replace("\r\n", "\n").strip(), cut


def find(start: Path | None = None) -> Project | None:
    """The nearest instructions file from `start` (default: the current folder) to the git root."""
    try:
        here = (start or Path.cwd()).resolve()
    except OSError:
        return None
    root = git_root(here) or here
    for folder in (here, *here.parents):
        for name in NAMES:
            candidate = folder / name
            try:
                real = candidate.resolve(strict=True)
                if not real.is_file() or not real.is_relative_to(root):
                    continue
            except OSError:
                continue
            loaded = _read(real)
            if loaded and loaded[0]:
                return Project(candidate, loaded[0], loaded[1])
        if folder == root:
            break
    return None


def with_project(project: Project | None, system: str | None) -> str | None:
    """The system prompt with the project instructions in front of it."""
    if project is None:
        return system
    return f"{project.text}\n\n{system}" if system else project.text


def size_label(tokens: int) -> str:
    """`850` or `1.2k`."""
    return f"{tokens / 1000:.1f}k" if tokens >= 1000 else str(tokens)


def describe(project: Project) -> str:
    """`using KUNJI.md (1.2k tokens)`"""
    return t("project.using", name=project.name, tokens=size_label(project.tokens))

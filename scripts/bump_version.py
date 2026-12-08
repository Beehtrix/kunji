"""Cut a release in the files: move [Unreleased] to a dated version section.

    python scripts/bump_version.py 0.2.0            # date defaults to today (UTC)
    python scripts/bump_version.py 0.2.0 --date 2026-01-31

It does three things:

* CHANGELOG.md: the "## [Unreleased]" entries move under "## [0.2.0] - <date>" and a fresh,
  empty "## [Unreleased]" is left on top. The compare links at the bottom are updated
  (`[Unreleased]` now compares against the new tag, and the new version gets a link).
* src/kunji/__init__.py: `__version__` is set (pyproject.toml reads the version from there).
* pyproject.toml: a literal `version = "..."` under [project] is updated if one ever exists.

It refuses to run if [Unreleased] is empty, if the version is not X.Y.Z, or if the version is
not newer than the latest released one. Nothing is written unless every check passes.
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "https://github.com/testwithsuraj/kunji"
VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
UNRELEASED_RE = re.compile(r"^## \[Unreleased\][^\n]*\n", re.M)
HEADING_RE = re.compile(r"^## \[", re.M)
RELEASED_RE = re.compile(r"^## \[(\d+\.\d+\.\d+)\]", re.M)
LINK_RE = re.compile(r"^\[([^\]]+)\]:\s*\S+\s*$", re.M)


class BumpError(Exception):
    pass


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def bump_changelog(text: str, version: str, date: str) -> str:
    """Return `text` with [Unreleased] released as `version`."""
    if not VERSION_RE.fullmatch(version):
        raise BumpError(f"version must look like 1.2.3, got {version!r}")
    start = UNRELEASED_RE.search(text)
    if not start:
        raise BumpError("CHANGELOG.md has no '## [Unreleased]' section")
    if re.search(rf"^## \[{re.escape(version)}\]", text, re.M):
        raise BumpError(f"CHANGELOG.md already has a section for {version}")
    nxt = HEADING_RE.search(text, start.end())
    end = nxt.start() if nxt else len(text)
    # Link definitions at the very end belong to the footer, not to the last section.
    body_and_links = text[start.end() : end]
    link_start = _first_link_offset(body_and_links)
    body = body_and_links[:link_start]
    footer = body_and_links[link_start:]
    if not _has_entries(body):
        raise BumpError("[Unreleased] is empty: add changelog entries before releasing")
    released = [m.group(1) for m in RELEASED_RE.finditer(text)]
    previous = max(released, key=_key) if released else None
    if previous and _key(version) <= _key(previous):
        raise BumpError(f"{version} is not newer than the latest release {previous}")

    new = (
        text[: start.start()]
        + "## [Unreleased]\n\n"
        + f"## [{version}] - {date}\n"
        + body.rstrip("\n")
        + "\n\n"
        + footer.lstrip("\n")
        + text[end:]
    )
    return _update_links(new, version, previous)


def _has_entries(body: str) -> bool:
    """True when `body` has a list item or paragraph, not just blank lines and headings.

    Same rule as `check_changelog.has_entries()`.
    """
    return any(line.strip() and not line.lstrip().startswith("#") for line in body.splitlines())


def _first_link_offset(chunk: str) -> int:
    """Offset where the trailing run of link definitions starts, or len(chunk)."""
    lines = chunk.splitlines(keepends=True)
    offset = len(chunk)
    for line in reversed(lines):
        if LINK_RE.match(line) or not line.strip():
            offset -= len(line)
        else:
            break
    # Only treat it as a footer if it really contains a link.
    return offset if LINK_RE.search(chunk[offset:]) else len(chunk)


def _update_links(text: str, version: str, previous: str | None) -> str:
    unreleased = f"[Unreleased]: {REPO}/compare/v{version}...HEAD"
    released = (
        f"[{version}]: {REPO}/compare/v{previous}...v{version}"
        if previous
        else (f"[{version}]: {REPO}/releases/tag/v{version}")
    )
    if re.search(r"^\[Unreleased\]:", text, re.M):
        text = re.sub(
            r"^\[Unreleased\]:.*$",
            lambda _m: unreleased + "\n" + released,
            text,
            count=1,
            flags=re.M,
        )
    else:
        text = text.rstrip("\n") + f"\n\n{unreleased}\n{released}\n"
    return text


def set_init_version(text: str, version: str) -> str:
    new, n = re.subn(
        r'^(__version__\s*=\s*)"[^"]*"', rf'\g<1>"{version}"', text, count=1, flags=re.M
    )
    if n != 1:
        raise BumpError("could not find __version__ in src/kunji/__init__.py")
    return new


def set_pyproject_version(text: str, version: str) -> str:
    """Update a literal `version = "..."` in [project], if there is one."""
    head = re.search(r"^\[project\]\n", text, re.M)
    if not head:
        return text
    following = re.search(r"^\[", text[head.end() :], re.M)
    end = head.end() + following.start() if following else len(text)
    block, n = re.subn(
        r'^(version\s*=\s*)"[^"]*"',
        rf'\g<1>"{version}"',
        text[head.end() : end],
        count=1,
        flags=re.M,
    )
    return text[: head.end()] + block + text[end:] if n else text


def bump(root: Path, version: str, date: str) -> list[Path]:
    """Apply the bump under `root`; returns the files written."""
    changelog = root / "CHANGELOG.md"
    init = root / "src" / "kunji" / "__init__.py"
    pyproject = root / "pyproject.toml"
    updates = {
        changelog: bump_changelog(changelog.read_text(encoding="utf-8"), version, date),
        init: set_init_version(init.read_text(encoding="utf-8"), version),
    }
    if pyproject.exists():
        updates[pyproject] = set_pyproject_version(pyproject.read_text(encoding="utf-8"), version)
    written = []
    for path, content in updates.items():
        if content != path.read_text(encoding="utf-8"):
            path.write_text(content, encoding="utf-8", newline="\n")
            written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Move [Unreleased] to a new version section.")
    parser.add_argument("version", help="new version, e.g. 0.2.0 (a leading v is ignored)")
    parser.add_argument("--date", help="release date YYYY-MM-DD (default: today, UTC)")
    args = parser.parse_args(argv)
    version = args.version.removeprefix("v")
    date = args.date or dt.datetime.now(dt.UTC).date().isoformat()
    try:
        dt.date.fromisoformat(date)
        written = bump(ROOT, version, date)
    except (BumpError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for path in written:
        print(f"updated {path.relative_to(ROOT)}")
    print(f"Next: review the diff, commit, and merge to release v{version}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""PR check: a change to src/ needs a CHANGELOG.md [Unreleased] entry.

    python scripts/check_changelog.py --labels "bug,skip-changelog" < changed_files.txt

Reads the changed file paths (one per line) from stdin or --files, and the PR labels from
--labels (comma separated). Passes when:

* no file under src/ changed, or
* the PR has the `skip-changelog` label, or
* CHANGELOG.md changed and its [Unreleased] section has entries, or
* it is a release PR (made by scripts/bump_version.py): the only src/ change is
  src/kunji/__init__.py and CHANGELOG.md has a section for the version set there. A release
  moves every entry out of [Unreleased], so that section is empty on purpose.

Exit 0 on pass, 1 on failure (with a message), 2 on bad usage.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_LABEL = "skip-changelog"
INIT = "src/kunji/__init__.py"


def unreleased_body(changelog: str) -> str:
    head = re.search(r"^## \[Unreleased\][^\n]*\n", changelog, re.M)
    if not head:
        return ""
    rest = changelog[head.end() :]
    stop = re.search(r"^## \[|^\[[^\]]+\]:\s", rest, re.M)
    return (rest[: stop.start()] if stop else rest).strip()


def has_entries(changelog: str) -> bool:
    """True when [Unreleased] holds at least one list item or paragraph (not just headings)."""
    body = unreleased_body(changelog)
    return any(line.strip() and not line.lstrip().startswith("#") for line in body.splitlines())


def read_version(init_text: str) -> str | None:
    match = re.search(r'^__version__ = "([^"]+)"', init_text, re.M)
    return match.group(1) if match else None


def has_version_section(changelog: str, version: str) -> bool:
    return re.search(rf"^## \[{re.escape(version)}\] - ", changelog, re.M) is not None


def check(
    changed: list[str], labels: list[str], changelog: str, version: str | None = None
) -> tuple[bool, str]:
    files = [f.strip().replace("\\", "/") for f in changed if f.strip()]
    if not any(f.startswith("src/") for f in files):
        return True, "No changes under src/, so no changelog entry is needed."
    if SKIP_LABEL in {label.strip() for label in labels}:
        return True, f"Skipped: the PR has the {SKIP_LABEL} label."
    if "CHANGELOG.md" not in files:
        return False, (
            "This PR changes src/ but not CHANGELOG.md. Add an entry under [Unreleased], or "
            f"ask a maintainer to add the {SKIP_LABEL} label."
        )
    src = [f for f in files if f.startswith("src/")]
    if src == [INIT] and version and has_version_section(changelog, version):
        return True, f"Release PR: CHANGELOG.md has a section for {version}."
    if not has_entries(changelog):
        return False, "CHANGELOG.md changed but its [Unreleased] section has no entries."
    return True, "CHANGELOG.md has [Unreleased] entries."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--labels", default="", help="comma separated PR labels")
    parser.add_argument("--files", help="file with changed paths, one per line (default: stdin)")
    parser.add_argument("--changelog", default=str(ROOT / "CHANGELOG.md"))
    parser.add_argument("--init", default=str(ROOT / INIT), help="file that sets __version__")
    args = parser.parse_args(argv)
    raw = Path(args.files).read_text(encoding="utf-8") if args.files else sys.stdin.read()  # NOSONAR: local CLI reads the caller-supplied path
    labels = [x for x in args.labels.split(",") if x.strip()]
    changelog = Path(args.changelog).read_text(encoding="utf-8")  # NOSONAR: local CLI reads the caller-supplied path
    init = Path(args.init)
    version = read_version(init.read_text(encoding="utf-8")) if init.is_file() else None  # NOSONAR: local CLI reads the caller-supplied path
    ok, message = check(raw.splitlines(), labels, changelog, version)
    print(message, file=sys.stderr if not ok else sys.stdout)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

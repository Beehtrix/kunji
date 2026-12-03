"""Every GitHub Action must be pinned to a full commit SHA, not a movable tag."""

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*(?P<ref>\S+)(?P<rest>.*)$")
PINNED = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
VERSION_COMMENT = re.compile(r"^\s+#\s*v\d+(\.\d+)*\S*\s*$")


def _uses_lines() -> list[tuple[str, int, str, str]]:
    found = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            match = USES.match(line)
            if match and not match["ref"].startswith("./"):
                found.append((path.name, number, match["ref"], match["rest"]))
    return found


@pytest.mark.skipif(not WORKFLOWS.is_dir(), reason="workflows are not in this checkout")
def test_actions_are_pinned_to_commit_sha_with_version_comment() -> None:
    uses = _uses_lines()
    assert uses, "no `uses:` lines found; the parser is out of date"
    unpinned = [f"{n}:{i} {ref}" for n, i, ref, _ in uses if not PINNED.match(ref)]
    assert not unpinned, f"pin to a full commit SHA: {unpinned}"
    uncommented = [f"{n}:{i} {ref}" for n, i, ref, rest in uses if not VERSION_COMMENT.match(rest)]
    assert not uncommented, f"add the version as a trailing comment: {uncommented}"

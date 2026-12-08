import importlib.util
import re
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bump = _load("bump_version")
chk = _load("check_changelog")
notes = _load("release_notes")

SAMPLE = """# Changelog

## [Unreleased]

### Added
- New thing.

## [0.1.0] - 2026-01-01

### Added
- First.
"""

WITH_LINKS = (
    SAMPLE
    + """
[Unreleased]: https://github.com/testwithsuraj/kunji/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/testwithsuraj/kunji/releases/tag/v0.1.0
"""
)


def test_bump_moves_unreleased():
    out = bump.bump_changelog(SAMPLE, "0.2.0", "2026-02-02")
    assert (
        "## [Unreleased]\n\n## [0.2.0] - 2026-02-02\n\n### Added\n- New thing.\n\n## [0.1.0]" in out
    )
    assert notes.section(out, "0.2.0") == "### Added\n- New thing."
    assert out.count("- New thing.") == 1


def test_bump_updates_existing_links():
    out = bump.bump_changelog(WITH_LINKS, "0.2.0", "2026-02-02")
    assert "[Unreleased]: https://github.com/testwithsuraj/kunji/compare/v0.2.0...HEAD" in out
    assert "[0.2.0]: https://github.com/testwithsuraj/kunji/compare/v0.1.0...v0.2.0" in out
    assert out.count("[Unreleased]:") == 1
    assert "[0.1.0]: https://github.com/testwithsuraj/kunji/releases/tag/v0.1.0" in out


def test_bump_adds_links_when_missing():
    out = bump.bump_changelog(SAMPLE, "0.2.0", "2026-02-02")
    assert "[Unreleased]: " in out
    assert "compare/v0.1.0...v0.2.0" in out


def test_bump_when_unreleased_is_last_section():
    text = "# Changelog\n\n## [Unreleased]\n\n- x\n"
    out = bump.bump_changelog(text, "0.1.0", "2026-01-01")
    assert "## [0.1.0] - 2026-01-01\n\n- x\n" in out


@pytest.mark.parametrize("version", ["1.2", "v1.2.3", "1.2.3-rc1", ""])
def test_bump_rejects_bad_version(version):
    with pytest.raises(bump.BumpError):
        bump.bump_changelog(SAMPLE, version, "2026-02-02")


def test_bump_rejects_empty_unreleased():
    empty = SAMPLE.replace("### Added\n- New thing.\n\n", "", 1)
    with pytest.raises(bump.BumpError, match="empty"):
        bump.bump_changelog(empty, "0.2.0", "2026-02-02")


def test_bump_rejects_headings_only_unreleased():
    headings_only = SAMPLE.replace("- New thing.\n", "", 1)
    with pytest.raises(bump.BumpError, match="empty"):
        bump.bump_changelog(headings_only, "0.2.0", "2026-02-02")


def test_bump_rejects_existing_version():
    with pytest.raises(bump.BumpError):
        bump.bump_changelog(SAMPLE, "0.1.0", "2026-02-02")


def test_bump_rejects_older_version():
    newer = SAMPLE.replace("0.1.0", "0.3.0")
    with pytest.raises(bump.BumpError, match="not newer"):
        bump.bump_changelog(newer, "0.2.0", "2026-02-02")


def test_init_and_pyproject_versions():
    assert bump.set_init_version('__version__ = "0.1.4"\n', "0.2.0") == '__version__ = "0.2.0"\n'
    toml = '[project]\nname = "x"\nversion = "0.1.4"\n\n[tool.x]\nversion = "9"\n'
    out = bump.set_pyproject_version(toml, "0.2.0")
    assert 'version = "0.2.0"' in out
    assert 'version = "9"' in out
    dynamic = '[project]\ndynamic = ["version"]\n'
    assert bump.set_pyproject_version(dynamic, "0.2.0") == dynamic


def test_bump_on_copy_of_real_files(tmp_path):
    (tmp_path / "src" / "kunji").mkdir(parents=True)
    shutil.copy(ROOT / "CHANGELOG.md", tmp_path / "CHANGELOG.md")
    shutil.copy(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    shutil.copy(ROOT / "src" / "kunji" / "__init__.py", tmp_path / "src" / "kunji" / "__init__.py")
    # The real [Unreleased] is empty right after a release, so give the copy an entry.
    real = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    head = re.search(r"^## \[Unreleased\][^\n]*\n", real, re.M)
    before = real[: head.end()] + "\n### Fixed\n- A synthetic entry.\n" + real[head.end() :]
    (tmp_path / "CHANGELOG.md").write_text(before, encoding="utf-8")
    written = bump.bump(tmp_path, "99.0.0", "2030-01-01")
    assert {p.name for p in written} >= {"CHANGELOG.md", "__init__.py"}
    after = (tmp_path / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "## [99.0.0] - 2030-01-01" in after
    assert notes.section(after, "99.0.0")
    latest = re.search(r"^## \[(\d+\.\d+\.\d+)\]", real, re.M).group(1)
    assert notes.section(after, latest) == notes.section(before, latest)
    assert '__version__ = "99.0.0"' in (tmp_path / "src/kunji/__init__.py").read_text()
    assert chk.has_entries(after) is False
    assert "A synthetic entry." in notes.section(after, "99.0.0")


def test_bump_failure_writes_nothing(tmp_path):
    (tmp_path / "src" / "kunji").mkdir(parents=True)
    (tmp_path / "CHANGELOG.md").write_text("# C\n\n## [Unreleased]\n\n", encoding="utf-8")
    init = tmp_path / "src" / "kunji" / "__init__.py"
    init.write_text('__version__ = "0.1.0"\n', encoding="utf-8")
    with pytest.raises(bump.BumpError):
        bump.bump(tmp_path, "0.2.0", "2030-01-01")
    assert init.read_text() == '__version__ = "0.1.0"\n'


def test_main_rejects_bad_date(capsys):
    assert bump.main(["0.2.0", "--date", "nope"]) == 1


# --- check_changelog ---

FILLED = "## [Unreleased]\n\n### Fixed\n- A fix.\n\n## [0.1.0] - 2026-01-01\n"
HEADINGS_ONLY = "## [Unreleased]\n\n### Fixed\n\n## [0.1.0] - 2026-01-01\n- old\n"


def test_check_no_src_change_passes():
    assert chk.check(["README.md", "tests/x.py"], [], HEADINGS_ONLY)[0]


def test_check_src_without_changelog_fails():
    ok, msg = chk.check(["src/kunji/cli.py"], [], FILLED)
    assert not ok
    assert "skip-changelog" in msg


def test_check_skip_label_passes():
    assert chk.check(["src/kunji/cli.py"], ["bug", "skip-changelog"], FILLED)[0]


def test_check_src_with_changelog_passes():
    assert chk.check(["src/kunji/cli.py", "CHANGELOG.md"], [], FILLED)[0]


def test_check_changelog_touched_but_empty_fails():
    assert not chk.check(["src/kunji/cli.py", "CHANGELOG.md"], [], HEADINGS_ONLY)[0]


def test_check_similar_paths_do_not_count():
    assert chk.check(["docs/src/x.md", "docs/CHANGELOG.md"], [], FILLED)[0]
    assert not chk.check(["src/a.py", "docs/CHANGELOG.md"], [], FILLED)[0]


RELEASED = "## [Unreleased]\n\n## [0.1.5] - 2026-12-08\n\n### Fixed\n- A fix.\n"


def test_check_release_pr_passes_with_empty_unreleased():
    ok, msg = chk.check([chk.INIT, "CHANGELOG.md"], [], RELEASED, "0.1.5")
    assert ok
    assert "0.1.5" in msg


def test_check_release_pr_needs_a_section_for_that_version():
    assert not chk.check([chk.INIT, "CHANGELOG.md"], [], RELEASED, "0.1.6")[0]
    assert not chk.check([chk.INIT, "CHANGELOG.md"], [], RELEASED, None)[0]


def test_check_release_exception_is_only_for_the_version_file():
    files = [chk.INIT, "src/kunji/cli.py", "CHANGELOG.md"]
    assert not chk.check(files, [], RELEASED, "0.1.5")[0]


def test_read_version():
    assert chk.read_version('"""Doc."""\n\n__version__ = "0.1.5"\n') == "0.1.5"
    assert chk.read_version("x = 1\n") is None


def test_check_main_release(tmp_path):
    files = tmp_path / "f.txt"
    files.write_text(f"{chk.INIT}\nCHANGELOG.md\n", encoding="utf-8")
    log = tmp_path / "c.md"
    log.write_text(RELEASED, encoding="utf-8")
    init = tmp_path / "init.py"
    init.write_text('__version__ = "0.1.5"\n', encoding="utf-8")
    args = ["--files", str(files), "--changelog", str(log), "--init", str(init)]
    assert chk.main(args) == 0
    init.write_text('__version__ = "0.1.6"\n', encoding="utf-8")
    assert chk.main(args) == 1


def test_check_main(tmp_path):
    files = tmp_path / "f.txt"
    files.write_text("src/kunji/a.py\nCHANGELOG.md\n", encoding="utf-8")
    log = tmp_path / "c.md"
    log.write_text(FILLED, encoding="utf-8")
    args = ["--files", str(files), "--changelog", str(log)]
    assert chk.main(args) == 0
    files.write_text("src/kunji/a.py\n", encoding="utf-8")
    assert chk.main(args) == 1
    assert chk.main([*args, "--labels", "skip-changelog"]) == 0

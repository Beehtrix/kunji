"""The tool step line at narrow, normal and wide terminals."""

import pytest

from kunji.ui import ToolStep, set_max_width

WIDTHS = (40, 80, 140)


@pytest.fixture(autouse=True)
def _width_cap():
    yield
    set_max_width(100)


def lines_of(console):
    return console.export_text(clear=False).splitlines()


@pytest.mark.parametrize("width", WIDTHS)
def test_ok_line_fits_and_keeps_name_and_end_of_target(console_at, width):
    set_max_width(200)
    console = console_at(width)
    target = "src/kunji/providers/some/very/deeply/nested/folder/openai_compat.py"
    console.print(ToolStep("read_file", target, "ok", 0.04, "18.4 KB", "filesystem"))
    (line,) = lines_of(console)
    assert len(line) <= width
    assert line.startswith("▸ read_file")
    if width == 140:
        assert target in line and "0.0s" in line and "18.4 KB" in line and "[filesystem]" in line
    else:
        assert target[-5:] in line and "…" in line


def test_wide_line_is_aligned_to_the_right(console_at):
    set_max_width(100)
    console = console_at(140)
    console.print(ToolStep("list_dir", "src", "ok", 1.25, "6 entries"))
    (line,) = lines_of(console)
    assert len(line.rstrip()) == 100 and line.rstrip().endswith("6 entries")


@pytest.mark.parametrize("width", WIDTHS)
@pytest.mark.parametrize("status", ["denied", "rejected", "stopped", "error"])
def test_failed_lines_use_a_cross_and_fit(console_at, width, status):
    set_max_width(200)
    console = console_at(width)
    console.print(ToolStep("read_file", ".env", status, 0.0, status))
    (line,) = lines_of(console)
    assert len(line) <= width and line.startswith("✗ read_file") and status in line


def test_target_whitespace_is_collapsed_and_never_wraps(console_at):
    console = console_at(40)
    console.print(ToolStep("read_file", "a\nb\tc " * 30, "ok", 0.0, ""))
    assert len(lines_of(console)) == 1


def test_ok_and_failed_lines_use_different_theme_styles(console_at):
    console = console_at(80)
    console.print(ToolStep("read_file", "a.txt", "ok", 0.0, "1 B"))
    console.print(ToolStep("read_file", "a.txt", "denied", 0.0, "denied"))
    ok, bad = console.export_text(styles=True, clear=False).splitlines()[:2]
    assert ok.split("▸")[0] != bad.split("✗")[0]  # accent versus error colour

"""Unit tests for cli.combine(): question + piped input + attached files. No network."""

import pytest

from kunji import attachments
from kunji.attachments import AttachmentError
from kunji.cli import combine


@pytest.fixture(autouse=True)
def _in_tmp(tmp_path, monkeypatch):
    # Attachment headers show paths relative to the working directory.
    monkeypatch.chdir(tmp_path)


def _write(tmp_path, name, text):
    path = tmp_path / name
    # Write exact bytes: write_text would turn "\n" into "\r\n" on Windows.
    path.write_bytes(text.encode("utf-8"))
    return str(path)


def test_question_only():
    assert combine("why?", "", None) == "why?"
    assert combine("why?", "", []) == "why?"


def test_nothing_at_all_is_empty_string():
    assert combine("", "", None) == ""


def test_question_with_piped_input():
    out = combine("fix this", "error: boom\n", None)
    assert out == "fix this\n\n```\nerror: boom\n```"


def test_piped_input_trailing_whitespace_is_stripped_but_leading_kept():
    out = combine("q", "  indented\nline  \n\n\n", None)
    assert out == "q\n\n```\n  indented\nline\n```"


def test_piped_input_without_question_is_passed_through_verbatim():
    assert combine("", "just text\n", None) == "just text\n"


@pytest.mark.parametrize("piped", ["", " ", "\n\n", " \t\r\n"])
def test_blank_piped_input_is_ignored(piped):
    assert combine("q", piped, None) == "q"
    assert combine("", piped, None) == ""


def test_question_with_file(tmp_path):
    path = _write(tmp_path, "a.py", "print(1)\n")
    assert combine("explain", "", [path]) == "explain\n\nFile: a.py\n```python\nprint(1)\n```"


def test_file_without_question_has_no_leading_blank_lines(tmp_path):
    path = _write(tmp_path, "notes.txt", "hello")
    assert combine("", "", [path]) == "File: notes.txt\n```text\nhello\n```"


def test_unknown_extension_has_no_language_tag(tmp_path):
    path = _write(tmp_path, "data.weird", "x")
    assert combine("q", "", [path]).endswith("File: data.weird\n```\nx\n```")


def test_question_piped_input_and_file_order(tmp_path):
    path = _write(tmp_path, "a.md", "# T\n")
    out = combine("review", "diff here\n", [path])
    assert out == "review\n\n```\ndiff here\n```\n\nFile: a.md\n```markdown\n# T\n```"


def test_piped_input_without_question_then_file(tmp_path):
    path = _write(tmp_path, "a.md", "# T\n")
    assert combine("", "piped\n", [path]) == "piped\n\n\nFile: a.md\n```markdown\n# T\n```"


def test_multiple_files_keep_given_order(tmp_path):
    a = _write(tmp_path, "a.py", "A\n")
    b = _write(tmp_path, "b.js", "B\n")
    out = combine("q", "", [b, a])
    assert out == "q\n\nFile: b.js\n```javascript\nB\n```\n\nFile: a.py\n```python\nA\n```"


def test_file_containing_code_fence_gets_longer_fence(tmp_path):
    path = _write(tmp_path, "r.md", "```py\nx\n```\n")
    out = combine("q", "", [path])
    assert out == "q\n\nFile: r.md\n````markdown\n```py\nx\n```\n````"


def test_quoted_and_padded_path_is_accepted(tmp_path):
    path = _write(tmp_path, "a.py", "1\n")
    assert "File: a.py" in combine("q", "", [f'  "{path}"  '])


def test_missing_file_raises(tmp_path):
    with pytest.raises(AttachmentError, match="File not found"):
        combine("q", "", [str(tmp_path / "nope.txt")])


def test_directory_raises(tmp_path):
    with pytest.raises(AttachmentError, match="is a folder"):
        combine("q", "", [str(tmp_path)])


def test_blank_path_raises():
    with pytest.raises(AttachmentError, match="No file path"):
        combine("q", "", ["  "])


def test_binary_file_raises(tmp_path):
    path = tmp_path / "blob.bin"
    path.write_bytes(b"ab\x00cd")
    with pytest.raises(AttachmentError, match="binary"):
        combine("q", "", [str(path)])


def test_nul_at_last_scanned_byte_raises(tmp_path):
    path = tmp_path / "edge.bin"
    path.write_bytes(b"a" * 8191 + b"\x00" + b"a" * 10)
    with pytest.raises(AttachmentError, match="binary"):
        combine("q", "", [str(path)])


def test_nul_just_past_scanned_window_is_accepted(tmp_path):
    path = tmp_path / "late.bin"
    path.write_bytes(b"a" * 8192 + b"\x00" + b"a" * 10)
    assert combine("q", "", [str(path)]).startswith("q\n\nFile: late.bin")


def test_oversized_file_raises(tmp_path):
    path = _write(tmp_path, "big.txt", "x" * (attachments.MAX_FILE_BYTES + 1))
    with pytest.raises(AttachmentError, match="per file"):
        combine("q", "", [path])


def test_file_at_size_limit_is_accepted(tmp_path):
    path = _write(tmp_path, "edge.txt", "x" * attachments.MAX_FILE_BYTES)
    assert combine("q", "", [path]).startswith("q\n\nFile: edge.txt")


def test_total_size_limit_raises(tmp_path):
    n = attachments.MAX_TOTAL_BYTES // attachments.MAX_FILE_BYTES + 1
    paths = [_write(tmp_path, f"f{i}.txt", "x" * attachments.MAX_FILE_BYTES) for i in range(n)]
    with pytest.raises(AttachmentError, match="add up to"):
        combine("q", "", paths)


def test_one_bad_file_fails_the_whole_call(tmp_path):
    good = _write(tmp_path, "ok.txt", "fine")
    with pytest.raises(AttachmentError):
        combine("q", "", [good, str(tmp_path / "missing.txt")])


def test_invalid_utf8_is_replaced_not_raised(tmp_path):
    path = tmp_path / "latin.txt"
    path.write_bytes(b"caf\xe9\n")
    assert "caf\ufffd" in combine("q", "", [str(path)])

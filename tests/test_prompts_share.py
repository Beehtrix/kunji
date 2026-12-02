"""kunji prompts export / import."""

import os
import stat

import pytest
import tomli_w
from typer.testing import CliRunner

from kunji import prompts
from kunji.cli import app

runner = CliRunner()


def test_round_trip(tmp_path):
    prompts.save("standup", "Notes: {input}", "Standup update")
    prompts.save("review-pr", "Review {git_diff}", "PR review")
    text = prompts.export_toml(["standup", "review-pr"])
    prompts.remove("standup")
    prompts.remove("review-pr")
    f = tmp_path / "p.toml"
    f.write_text(text, encoding="utf-8")
    result = runner.invoke(app, ["prompts", "import", str(f)])
    assert result.exit_code == 0, result.output
    got = prompts.user_prompts()
    assert got["standup"].template == "Notes: {input}"
    assert got["standup"].description == "Standup update"
    assert got["review-pr"].needs_git


def test_export_all_and_stdout():
    prompts.save("a", "x {input}")
    prompts.save("b", "y {input}")
    result = runner.invoke(app, ["prompts", "export"])
    assert result.exit_code == 0
    assert set(prompts.parse_bundle(result.output)) == {"a", "b"}


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX only")
def test_export_output_is_private(tmp_path):
    prompts.save("a", "x {input}")
    out = tmp_path / "out.toml"
    out.write_text("old", encoding="utf-8")
    out.chmod(0o644)
    result = runner.invoke(app, ["prompts", "export", "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    assert set(prompts.parse_bundle(out.read_text(encoding="utf-8"))) == {"a"}


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX only")
def test_export_leaves_existing_directory_permissions(tmp_path):
    prompts.save("a", "x {input}")
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    result = runner.invoke(app, ["prompts", "export", "-o", str(shared / "p.toml")])
    assert result.exit_code == 0, result.output
    assert stat.S_IMODE(shared.stat().st_mode) == 0o755
    assert stat.S_IMODE((shared / "p.toml").stat().st_mode) == 0o600


def test_export_errors():
    assert runner.invoke(app, ["prompts", "export"]).exit_code == 1  # none of yours
    prompts.save("a", "x")
    assert runner.invoke(app, ["prompts", "export", "nope"]).exit_code == 1
    result = runner.invoke(app, ["prompts", "export", "explain"])  # untouched built-in
    assert result.exit_code == 1
    prompts.save("explain", "mine")
    assert runner.invoke(app, ["prompts", "export", "explain"]).exit_code == 0


@pytest.mark.parametrize(
    "text",
    [
        '[Bad_Name]\ntemplate = "x"\n',
        '[ok]\ntemplate = "  "\n',
        '[ok]\ndescription = "a"\n',
        '[ok]\ntemplate = "x"\nextra = 1\n',
        '[ok]\ntemplate = "x"\ndescription = "a\\nb"\n',
        "ok = 5\n",
        "not toml [",
        "",
    ],
)
def test_invalid_rejected(text):
    with pytest.raises(prompts.PromptError):
        prompts.parse_bundle(text)


def test_one_invalid_imports_nothing(tmp_path):
    f = tmp_path / "p.toml"
    f.write_text('[good]\ntemplate = "x"\n\n[BAD]\ntemplate = "y"\n', encoding="utf-8")
    result = runner.invoke(app, ["prompts", "import", str(f), "--yes"])
    assert result.exit_code == 1
    assert prompts.user_prompts() == {}


def test_replace_needs_confirmation(tmp_path):
    prompts.save("a", "old")
    f = tmp_path / "p.toml"
    f.write_text('[a]\ntemplate = "new"\n\n[b]\ntemplate = "added"\n', encoding="utf-8")
    result = runner.invoke(app, ["prompts", "import", str(f)])  # not a terminal
    assert result.exit_code == 2
    assert prompts.user_prompts()["a"].template == "old"
    assert "b" not in prompts.user_prompts()
    result = runner.invoke(app, ["prompts", "import", str(f), "--yes"])
    assert result.exit_code == 0
    assert "Replace (yours): @a" in result.output and "Add: @b" in result.output
    assert prompts.user_prompts()["a"].template == "new"


def test_new_only_needs_no_confirmation_and_same_is_noop(tmp_path):
    f = tmp_path / "p.toml"
    f.write_text('[b]\ntemplate = "added"\n', encoding="utf-8")
    assert runner.invoke(app, ["prompts", "import", str(f)]).exit_code == 0
    result = runner.invoke(app, ["prompts", "import", str(f)])
    assert result.exit_code == 0 and "Unchanged: @b" in result.output


def test_builtin_name_overrides_with_confirmation(tmp_path):
    f = tmp_path / "p.toml"
    f.write_text('[explain]\ntemplate = "mine {input}"\n', encoding="utf-8")
    assert runner.invoke(app, ["prompts", "import", str(f)]).exit_code == 2
    result = runner.invoke(app, ["prompts", "import", str(f), "-y"])
    assert "Replace built-in: @explain" in result.output
    assert prompts.get("explain").template == "mine {input}"


def test_missing_file():
    assert runner.invoke(app, ["prompts", "import", "nope.toml"]).exit_code == 1


def test_deeply_nested_toml_is_a_friendly_error(tmp_path):
    f = tmp_path / "p.toml"
    f.write_text("a = " + "[" * 50_000, encoding="utf-8")
    result = runner.invoke(app, ["prompts", "import", str(f)])
    assert result.exit_code == 1
    assert "nested too deeply" in result.output


def test_oversized_file_is_not_fully_read(tmp_path):
    f = tmp_path / "p.toml"
    f.write_bytes(b"#" * (prompts.MAX_IMPORT_BYTES + 10))
    with pytest.raises(prompts.PromptError, match="too large"):
        prompts.read_bundle_file(f)
    assert runner.invoke(app, ["prompts", "import", str(f)]).exit_code == 1


def test_unreadable_existing_prompt_needs_confirmation(tmp_path):
    folder = prompts.prompts_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "a.md").write_bytes(b"\xff\xfe not utf-8")
    f = tmp_path / "p.toml"
    f.write_text('[a]\ntemplate = "new"\n', encoding="utf-8")
    plan = prompts.plan_import(prompts.parse_bundle(f.read_text(encoding="utf-8")))
    assert plan["replace"] == ["a"] and plan["new"] == []


def test_export_over_limit_warns(monkeypatch):
    prompts.save("a", "x")
    monkeypatch.setattr(prompts, "MAX_IMPORT_BYTES", 5)
    result = runner.invoke(app, ["prompts", "export"])
    assert result.exit_code == 0
    assert "over 1 MB" in result.output


@pytest.mark.parametrize("sep", ["\u2028", "\u2029", "\x85", "\x0b", "\x0c", "\x1c", "\r"])
def test_description_line_separators_rejected(sep):
    text = tomli_w.dumps({"ok": {"template": "x", "description": f"First{sep}Second"}})
    with pytest.raises(prompts.PromptError, match="one line"):
        prompts.parse_bundle(text)


def test_imported_description_survives_reload(tmp_path):
    f = tmp_path / "p.toml"
    f.write_text('[ok]\ntemplate = "x"\ndescription = "  Some text  "\n', encoding="utf-8")
    assert runner.invoke(app, ["prompts", "import", str(f)]).exit_code == 0
    assert prompts.user_prompts()["ok"].description == "Some text"

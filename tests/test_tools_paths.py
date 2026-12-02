"""Path rules for the built-in tools: they hold for every call, approved or not."""

import os

import pytest

from kunji import config
from kunji.config import Config, ConfigError, validate_setting
from kunji.tools import (
    BUILTIN_TOOLS,
    MAX_LIST_ENTRIES,
    ToolContext,
    ToolError,
    ToolSession,
    check_path,
    make_context,
    truncate,
)


@pytest.fixture
def world(tmp_path):
    home = tmp_path / "home"
    root = tmp_path / "proj"
    for d in (home / ".ssh", home / ".aws", root / "sub", root / ".git", tmp_path / "outside"):
        d.mkdir(parents=True)
    (root / "ok.txt").write_text("fine", encoding="utf-8")
    (root / "sub" / "n.txt").write_text("nested", encoding="utf-8")
    (root / ".env").write_text("TOKEN=1", encoding="utf-8")
    (root / ".env.local").write_text("TOKEN=2", encoding="utf-8")
    (root / "cert.PEM").write_text("pem", encoding="utf-8")
    (root / "id_rsa").write_text("rsa", encoding="utf-8")
    (root / "id_rsa.pub").write_text("rsa", encoding="utf-8")
    (root / ".git" / "config").write_text("[core]", encoding="utf-8")
    (home / ".ssh" / "known").write_text("h", encoding="utf-8")
    (tmp_path / "outside" / "secret.txt").write_text("nope", encoding="utf-8")
    return tmp_path


def ctx_for(world, **kw):
    root = world / "proj"
    return ToolContext([root.resolve()], [], [(world / "kunji").resolve()], (world / "home"), **kw)


def read(ctx, path):
    return BUILTIN_TOOLS["read_file"].run({"path": path}, ctx)


def test_reads_inside_the_root_relative_and_absolute(world):
    ctx = ctx_for(world)
    assert read(ctx, "ok.txt") == "fine"
    assert read(ctx, "sub/n.txt") == "nested"
    assert read(ctx, str(world / "proj" / "ok.txt")) == "fine"


@pytest.mark.parametrize(
    "path",
    [
        "../outside/secret.txt",
        "sub/../../outside/secret.txt",
        "/etc/passwd",
        "~/anything",
        "",
        None,
        "bad\x00name",
    ],
)
def test_paths_outside_the_roots_are_refused(world, path):
    with pytest.raises(ToolError):
        check_path(path, ctx_for(world))


@pytest.mark.parametrize(
    "path",
    [".env", ".env.local", "cert.PEM", "id_rsa", "id_rsa.pub", ".git/config"],
)
def test_deny_list_inside_the_root(world, path):
    ctx = ctx_for(world)
    with pytest.raises(ToolError, match="private"):
        check_path(path, ctx)
    with pytest.raises(ToolError, match="private"):
        read(ctx, path)


def test_ssh_aws_and_kunji_dirs_are_denied_even_when_inside_the_roots(world):
    ctx = ToolContext([world.resolve()], [], [(world / "kunji").resolve()], world / "home")
    (world / "kunji").mkdir()
    (world / "kunji" / "config.toml").write_text("k", encoding="utf-8")
    for path in (world / "home" / ".ssh" / "known", world / "kunji" / "config.toml"):
        with pytest.raises(ToolError, match="private"):
            check_path(str(path), ctx)


def test_symlinks_are_followed_before_checking(world):
    root = world / "proj"
    os.symlink(world / "outside" / "secret.txt", root / "link_out.txt")
    os.symlink(root / ".env", root / "innocent.txt")
    os.symlink(world / "outside", root / "dir_out")
    ctx = ctx_for(world)
    with pytest.raises(ToolError, match="outside"):
        check_path("link_out.txt", ctx)
    with pytest.raises(ToolError, match="private"):
        check_path("innocent.txt", ctx)
    with pytest.raises(ToolError, match="outside"):
        check_path("dir_out/secret.txt", ctx)


def test_allow_paths_lifts_the_deny_list_but_not_the_roots(world):
    root = (world / "proj").resolve()
    ctx = ToolContext([root], [root / ".env"], [], world / "home")
    assert read(ctx, ".env") == "TOKEN=1"
    with pytest.raises(ToolError, match="private"):
        check_path(".env.local", ctx)
    outside = ToolContext([root], [(world / "outside").resolve()], [], world / "home")
    with pytest.raises(ToolError, match="outside"):
        check_path(str(world / "outside" / "secret.txt"), outside)


def test_env_variables_in_paths_are_not_expanded(world, monkeypatch):
    monkeypatch.setenv("SOMEDIR", str(world / "outside"))
    with pytest.raises(ToolError, match="not found|File not found"):
        read(ctx_for(world), "$SOMEDIR/secret.txt")


def test_read_file_rules_match_attachments(world):
    root = world / "proj"
    (root / "bin.dat").write_bytes(b"ab\x00cd")
    (root / "huge.txt").write_text("z" * 300_000, encoding="utf-8")
    (root / "p.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 40)
    ctx = ctx_for(world)
    for name, word in (("bin.dat", "binary"), ("huge.txt", "limit"), ("p.png", "image")):
        with pytest.raises(ToolError, match=word):
            read(ctx, name)
    with pytest.raises(ToolError, match="not a regular file"):
        read(ctx, "sub")
    with pytest.raises(ToolError, match="not found"):
        read(ctx, "missing.txt")


def test_list_dir_hides_private_files_and_marks_folders(world):
    text = BUILTIN_TOOLS["list_dir"].run({"path": "."}, ctx_for(world))
    names = text.splitlines()
    assert "sub/" in names and "ok.txt" in names
    assert ".env" not in names and "id_rsa" not in names and "cert.PEM" not in names
    assert BUILTIN_TOOLS["list_dir"].run({}, ctx_for(world)) == text  # path defaults to "."
    with pytest.raises(ToolError, match="not a folder"):
        BUILTIN_TOOLS["list_dir"].run({"path": "ok.txt"}, ctx_for(world))


def test_list_dir_is_capped(world):
    big = world / "proj" / "many"
    big.mkdir()
    for i in range(MAX_LIST_ENTRIES + 20):
        (big / f"f{i:04}.txt").write_text("", encoding="utf-8")
    text = BUILTIN_TOOLS["list_dir"].run({"path": "many"}, ctx_for(world))
    assert f"[truncated, {MAX_LIST_ENTRIES + 20} entries in total" in text


def test_truncate_marks_multibyte_text():
    cut = truncate("é" * 50, 90)
    assert len(cut.encode()) <= 90 and cut.startswith("é")
    assert "[truncated, 100 bytes in total, first " in cut
    assert truncate("short", 100) == "short"


def test_make_context_uses_config_and_the_start_directory(tmp_path, monkeypatch):
    proj = tmp_path / "p"
    proj.mkdir()
    cfg = Config.load()
    ctx = make_context(cfg, proj)
    assert ctx.roots == [proj.resolve()]
    cfg.set("tools.roots", [".", str(tmp_path / "extra")])
    cfg.set("tools.allow_paths", [".env"])
    ctx = make_context(cfg, proj)
    assert ctx.roots == [proj.resolve(), (tmp_path / "extra").resolve()]
    assert ctx.allow_paths == [(proj / ".env").resolve()]
    assert (
        config.config_dir().resolve() in ctx.private and config.data_dir().resolve() in ctx.private
    )


def test_session_from_config_defaults_and_bad_values():
    cfg = Config.load()
    session = ToolSession.from_config(cfg)
    assert sorted(session.tools) == ["list_dir", "read_file"] and session.max_steps == 8
    cfg.set("tools.max_steps", 99)  # hand-edited file: fall back rather than run away
    cfg.set("tools.builtin", ["read_file"])
    session = ToolSession.from_config(cfg)
    assert list(session.tools) == ["read_file"] and session.max_steps == 8


@pytest.mark.parametrize(
    "key,value",
    [
        ("tools.enabled", "yes"),
        ("tools.max_steps", 0),
        ("tools.max_steps", 26),
        ("tools.max_steps", True),
        ("tools.max_steps", "8"),
        ("tools.roots", "."),
        ("tools.roots", []),
        ("tools.roots", [1]),
        ("tools.builtin", ["rm_rf"]),
        ("tools.allow_paths", "x"),
    ],
)
def test_invalid_tool_settings_are_rejected(key, value):
    with pytest.raises(ConfigError):
        validate_setting(key, value)


@pytest.mark.parametrize(
    "key,value",
    [
        ("tools.enabled", True),
        ("tools.max_steps", 25),
        ("tools.max_steps", 1),
        ("tools.roots", ["."]),
        ("tools.builtin", []),
        ("tools.allow_paths", []),
    ],
)
def test_valid_tool_settings_pass(key, value):
    validate_setting(key, value)


def test_tools_are_off_by_default_and_documented_in_defaults():
    assert Config.load().get("tools.enabled") is False
    assert Config.load().get("tools.max_steps") == 8


@pytest.mark.parametrize("name", [".envrc", ".env-secret", ".ENV", ".Env.Local", "ID_RSA"])
def test_every_env_prefixed_file_is_denied(world, name):
    (world / "proj" / name).write_text("secret", encoding="utf-8")
    ctx = ctx_for(world)
    with pytest.raises(ToolError, match="private"):
        read(ctx, name)
    assert name not in BUILTIN_TOOLS["list_dir"].run({"path": "."}, ctx).split("\n")


def test_symlink_to_a_secret_is_denied_and_not_listed(world):
    proj = world / "proj"
    (proj / ".envrc").write_text("secret", encoding="utf-8")
    (proj / "innocent.txt").symlink_to(proj / ".envrc")
    ctx = ctx_for(world)
    with pytest.raises(ToolError, match="private"):
        read(ctx, "innocent.txt")
    assert "innocent.txt" not in BUILTIN_TOOLS["list_dir"].run({"path": "."}, ctx)


def test_home_folders_are_denied_whatever_the_case(world):
    ctx = ctx_for(world)
    ctx.roots.append((world / "home").resolve())
    ctx.home = (world / "home").resolve()
    for name in (".SSH", ".Ssh"):
        with pytest.raises(ToolError):
            check_path(str(world / "home" / name / "known"), ctx)


@pytest.mark.parametrize(
    "raw", ["~no_such_user_kunji/file", "a\x00b", "x" * 5000, "/".join(["y" * 300] * 3)]
)
def test_bad_model_paths_are_tool_errors_not_crashes(world, raw):
    ctx = ctx_for(world)
    for tool in BUILTIN_TOOLS.values():
        with pytest.raises(ToolError):
            tool.check({"path": raw}, ctx)
        with pytest.raises(ToolError):
            tool.run({"path": raw}, ctx)

"""Project instructions: KUNJI.md / AGENTS.md added to the system prompt."""

import pytest
from typer.testing import CliRunner

import kunji.cli as cli
import kunji.engine as engine
from kunji import project
from kunji.chat import ChatSession
from kunji.cli import app
from kunji.config import Config

runner = CliRunner()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A git repo with a sub folder, as the current folder; one level above it is outside."""
    root = tmp_path / "outside" / "repo"
    (root / ".git").mkdir(parents=True)
    sub = root / "src" / "pkg"
    sub.mkdir(parents=True)
    monkeypatch.chdir(sub)
    return root


def test_finds_kunji_md_in_the_current_folder(repo):
    (repo / "src" / "pkg" / "KUNJI.md").write_text("Use pytest.\n", encoding="utf-8")
    found = project.find()
    assert found is not None
    assert (found.name, found.text, found.truncated) == ("KUNJI.md", "Use pytest.", False)


def test_finds_a_file_in_a_parent_up_to_the_git_root(repo):
    (repo / "KUNJI.md").write_text("Root rules", encoding="utf-8")
    found = project.find()
    assert found is not None and found.text == "Root rules"


def test_nearest_folder_wins_and_kunji_md_beats_agents_md(repo):
    (repo / "KUNJI.md").write_text("root", encoding="utf-8")
    (repo / "src" / "AGENTS.md").write_text("src agents", encoding="utf-8")
    found = project.find()
    assert found is not None and found.text == "src agents"
    (repo / "src" / "KUNJI.md").write_text("src kunji", encoding="utf-8")
    found = project.find()
    assert found is not None and found.text == "src kunji"


def test_agents_md_is_the_fallback(repo):
    (repo / "AGENTS.md").write_text("agents", encoding="utf-8")
    found = project.find()
    assert found is not None and (found.name, found.text) == ("AGENTS.md", "agents")


def test_never_reads_above_the_git_root(repo):
    (repo.parent / "KUNJI.md").write_text("outside the repo", encoding="utf-8")
    assert project.find() is None


def test_without_a_git_root_only_the_current_folder_counts(tmp_path, monkeypatch):
    folder = tmp_path / "a" / "b"
    folder.mkdir(parents=True)
    (tmp_path / "a" / "KUNJI.md").write_text("parent", encoding="utf-8")
    monkeypatch.chdir(folder)
    assert project.find() is None
    (folder / "KUNJI.md").write_text("here", encoding="utf-8")
    found = project.find()
    assert found is not None and found.text == "here"


def test_ignores_a_link_that_points_outside_the_git_root(repo, tmp_path):
    secret = tmp_path / "secret.md"
    secret.write_text("do not read", encoding="utf-8")
    try:
        (repo / "KUNJI.md").symlink_to(secret)
    except OSError:
        pytest.skip("symlinks are not available here")
    assert project.find() is None


def test_empty_file_is_ignored_and_next_name_is_tried(repo):
    (repo / "KUNJI.md").write_text("  \n\n", encoding="utf-8")
    (repo / "AGENTS.md").write_text("agents", encoding="utf-8")
    found = project.find()
    assert found is not None and found.name == "AGENTS.md"


def test_long_file_is_cut_at_32_kb(repo):
    (repo / "KUNJI.md").write_text("x" * (project.MAX_BYTES + 500), encoding="utf-8")
    found = project.find()
    assert found is not None
    assert found.truncated and len(found.text) == project.MAX_BYTES
    (repo / "KUNJI.md").write_text("x" * project.MAX_BYTES, encoding="utf-8")
    found = project.find()
    assert found is not None and not found.truncated


def test_a_cut_in_the_middle_of_a_character_does_not_fail(repo):
    (repo / "KUNJI.md").write_text("é" * project.MAX_BYTES, encoding="utf-8")
    found = project.find()
    assert found is not None and found.truncated and found.text.startswith("é")


def test_with_project_puts_the_instructions_first():
    found = project.Project(project.Path("KUNJI.md"), "Be brief.")
    assert project.with_project(found, "You are a tutor.") == "Be brief.\n\nYou are a tutor."
    assert project.with_project(found, "") == "Be brief."
    assert project.with_project(found, None) == "Be brief."
    assert project.with_project(None, "x") == "x"


def test_describe_shows_name_and_size():
    small = project.Project(project.Path("KUNJI.md"), "x" * 400)
    big = project.Project(project.Path("AGENTS.md"), "x" * 4800)
    assert project.describe(small) == "using KUNJI.md (100 tokens)"
    assert project.describe(big) == "using AGENTS.md (1.2k tokens)"


# --- through the CLI --------------------------------------------------------------------------


@pytest.fixture
def sent(monkeypatch):
    calls = []

    def fake_stream_turn(cfg, spec, model_id, messages, system, **kwargs):
        calls.append(system)

    monkeypatch.setattr(engine, "stream_turn", fake_stream_turn)
    return calls


@pytest.fixture
def started(monkeypatch):
    sessions = []
    monkeypatch.setattr(cli, "require_interactive", lambda *a, **k: None)
    monkeypatch.setattr(ChatSession, "run", lambda self: sessions.append(self))
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    cfg.set("chat.system_prompt", "from config")
    cfg.save()
    return sessions


def _ask(*args):
    return runner.invoke(app, ["ask", "-m", "ollama:llama", "--raw", *args, "hello"])


def test_ask_sends_project_text_before_the_configured_prompt(repo, sent):
    (repo / "KUNJI.md").write_text("Project rules", encoding="utf-8")
    Config.load().save()
    cfg = Config.load()
    cfg.set("chat.system_prompt", "from config")
    cfg.save()
    assert _ask().exit_code == 0
    assert _ask("-s", "inline").exit_code == 0
    assert sent == ["Project rules\n\nfrom config", "Project rules\n\ninline"]


def test_ask_no_project_and_the_setting_turn_it_off(repo, sent):
    (repo / "KUNJI.md").write_text("Project rules", encoding="utf-8")
    assert _ask("--no-project").exit_code == 0
    cfg = Config.load()
    cfg.set("chat.project_file", False)
    cfg.save()
    assert _ask().exit_code == 0
    assert sent == ["", ""]


def test_ask_without_a_file_is_unchanged(repo, sent):
    assert _ask("-s", "inline").exit_code == 0
    assert sent == ["inline"]


def test_ask_warns_when_the_file_is_cut(repo, sent):
    (repo / "KUNJI.md").write_text("x" * (project.MAX_BYTES + 1), encoding="utf-8")
    result = _ask()
    assert result.exit_code == 0
    assert "only the first 32 KB are used" in result.output
    assert len(sent[0]) == project.MAX_BYTES


def test_chat_starts_with_the_project_text_and_remembers_the_file(repo, started):
    (repo / "KUNJI.md").write_text("Project rules", encoding="utf-8")
    assert runner.invoke(app, ["chat"]).exit_code == 0
    assert runner.invoke(app, ["chat", "--no-project"]).exit_code == 0
    session, plain = started
    assert session.system == "Project rules\n\nfrom config"
    assert session.project is not None and session.project.name == "KUNJI.md"
    assert plain.system == "from config" and plain.project is None


def test_chat_resume_keeps_the_saved_system_prompt(repo, started):
    from kunji import history

    (repo / "KUNJI.md").write_text("Project rules", encoding="utf-8")
    record = history.new_record("ollama:llama", "saved prompt")
    record.messages = [{"role": "user", "content": "hi"}]
    history.save(record)
    assert runner.invoke(app, ["chat", "--resume", record.id]).exit_code == 0
    assert started[0].system == "saved prompt" and started[0].project is None


def test_header_and_context_command_show_what_was_loaded(repo, console_at):
    (repo / "KUNJI.md").write_text("x" * 4800, encoding="utf-8")
    for width in (40, 80, 200):
        console = console_at(width)
        cfg = Config.load()
        cfg.set("default_model", "ollama:llama")
        session = ChatSession(cfg, project=project.find())
        session.header()
        session.command("/context")
        out = console.export_text(styles=False, clear=False)
        assert out.count("using KUNJI.md (1.2k tokens)") == 2, (width, out)
        assert "apply to the next chat" in " ".join(out.split())
        assert all(len(line) <= width for line in out.splitlines())


def test_context_command_without_a_file(repo, console_at):
    console = console_at(100)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    ChatSession(cfg).command("/context")
    assert "No project instructions loaded" in console.export_text(styles=False, clear=False)


def test_a_link_loop_is_skipped_and_the_next_file_is_used(repo):
    loop = repo / "KUNJI.md"
    try:
        loop.symlink_to(loop)
    except OSError:
        pytest.skip("symlinks are not available here")
    assert project.find() is None
    (repo / "AGENTS.md").write_text("agents", encoding="utf-8")
    found = project.find()
    assert found is not None and found.name == "AGENTS.md"


def test_chat_from_the_home_menu_loads_the_project_file(repo, monkeypatch):
    from kunji.home import Home

    (repo / "KUNJI.md").write_text("Project rules", encoding="utf-8")
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    cfg.set("chat.system_prompt", "from config")
    cfg.save()
    sessions = []
    monkeypatch.setattr(ChatSession, "run", lambda self: sessions.append(self))
    Home()._chat()
    assert sessions[0].system == "Project rules\n\nfrom config"
    assert sessions[0].project is not None


def test_home_menu_resume_keeps_the_saved_system_prompt(repo, monkeypatch):
    from kunji import history
    from kunji.home import Home

    (repo / "KUNJI.md").write_text("Project rules", encoding="utf-8")
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    cfg.save()
    record = history.new_record("ollama:llama", "saved prompt")
    sessions = []
    monkeypatch.setattr(ChatSession, "run", lambda self: sessions.append(self))
    Home()._chat(record)
    assert sessions[0].system == "saved prompt" and sessions[0].project is None


def test_system_command_replaces_the_project_instructions(repo, console_at):
    (repo / "KUNJI.md").write_text("Project rules", encoding="utf-8")
    console = console_at(100)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg, system="Project rules", project=project.find())
    session.command("/system")  # only shows the prompt
    assert session.project is not None
    session.command("/system off")
    assert session.project is None
    session.command("/context")
    assert "No project instructions loaded" in console.export_text(styles=False, clear=False)

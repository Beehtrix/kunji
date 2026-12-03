"""KUNJI.md / AGENTS.md project instructions in the system prompt of chat and ask."""

import json
import os

import httpx
import pytest
from typer.testing import CliRunner

import kunji.chat as chat_module
import kunji.cli as cli
import kunji.engine as engine
from kunji import project
from kunji.chat import ChatSession
from kunji.cli import app
from kunji.config import Config

runner = CliRunner()
SSE = b'data: {"choices": [{"delta": {"content": "ok"}}]}\n\ndata: [DONE]\n\n'


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A git repo with a sub folder; the current folder is the sub folder."""
    root = tmp_path / "repo"
    sub = root / "src" / "app"
    sub.mkdir(parents=True)
    (root / ".git").mkdir()
    monkeypatch.chdir(sub)
    return root


@pytest.fixture
def requests(monkeypatch):
    """Send every turn through a MockTransport and record the request bodies."""
    bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, content=SSE)

    real = engine.stream_turn

    def wrapped(*args, **kwargs):
        return real(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(engine, "stream_turn", wrapped)
    monkeypatch.setattr(chat_module, "stream_turn", wrapped)
    return bodies


def _system_of(body: dict) -> str:
    return "\n".join(m["content"] for m in body["messages"] if m["role"] == "system")


def _ask(*args):
    return runner.invoke(app, ["ask", "-m", "ollama:llama", "--raw", *args, "hello"])


def test_finds_file_in_a_parent_folder_up_to_the_git_root(repo):
    (repo / "KUNJI.md").write_text("Use tabs.\n")

    found = project.find()

    assert found is not None
    assert found.name == "KUNJI.md"
    assert found.text == "Use tabs."
    assert found.path == (repo / "KUNJI.md").resolve()


def test_nearest_folder_wins_and_kunji_beats_agents(repo):
    (repo / "KUNJI.md").write_text("root")
    (repo / "src" / "AGENTS.md").write_text("src agents")
    assert project.find().text == "src agents"
    (repo / "src" / "KUNJI.md").write_text("src kunji")
    assert project.find().text == "src kunji"


def test_agents_md_is_the_fallback(repo):
    (repo / "AGENTS.md").write_text("agents")
    found = project.find()
    assert found is not None and found.name == "AGENTS.md"


def test_never_reads_above_the_git_root(tmp_path, repo):
    (tmp_path / "KUNJI.md").write_text("outside the repo")
    assert project.find() is None


def test_without_a_git_root_only_the_current_folder_is_read(tmp_path, monkeypatch):
    folder = tmp_path / "plain" / "child"
    folder.mkdir(parents=True)
    (tmp_path / "plain" / "KUNJI.md").write_text("parent")
    monkeypatch.chdir(folder)
    assert project.find() is None
    (folder / "KUNJI.md").write_text("here")
    assert project.find().text == "here"


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_a_link_pointing_outside_the_repo_is_ignored(tmp_path, repo):
    secret = tmp_path / "secret.md"
    secret.write_text("do not read")
    (repo / "src" / "app" / "KUNJI.md").symlink_to(secret)
    assert project.find() is None


def test_big_file_is_cut_at_32_kb_and_flagged(repo):
    (repo / "KUNJI.md").write_text("x" * (project.MAX_BYTES + 500))

    found = project.find()

    assert found.truncated is True
    assert len(found.text.encode()) == project.MAX_BYTES
    assert found.size == project.MAX_BYTES + 500


def test_ask_adds_the_file_after_your_system_prompt(repo, requests):
    (repo / "KUNJI.md").write_text("Answer in French.")

    result = _ask("-s", "Be brief.")

    assert result.exit_code == 0, result.output
    system = _system_of(requests[0])
    assert system.startswith("Be brief.")
    assert "Answer in French." in system


def test_ask_no_project_flag_skips_the_file(repo, requests):
    (repo / "KUNJI.md").write_text("Answer in French.")

    result = _ask("--no-project")

    assert result.exit_code == 0, result.output
    assert "French" not in _system_of(requests[0])


def test_ask_config_off_skips_the_file(repo, requests):
    (repo / "KUNJI.md").write_text("Answer in French.")
    cfg = Config.load()
    cfg.set("chat.project_file", False)
    cfg.save()

    result = _ask()

    assert result.exit_code == 0, result.output
    assert "French" not in _system_of(requests[0])


def test_ask_warns_when_the_file_is_over_the_cap(repo, requests):
    (repo / "KUNJI.md").write_text("y" * (project.MAX_BYTES + 1))

    result = _ask()

    assert result.exit_code == 0, result.output
    assert "32 KB" in result.output
    assert _system_of(requests[0]).count("y") == project.MAX_BYTES


def _session(**kwargs):
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    return ChatSession(cfg, **kwargs)


def test_chat_sends_the_file_but_keeps_your_system_prompt_separate(repo, requests):
    (repo / "KUNJI.md").write_text("Project rule: be terse.")
    session = _session(system="Mine.", no_history=True)

    assert session.send("hi")

    assert "Project rule: be terse." in _system_of(requests[0])
    assert session.system == "Mine."  # saved chats do not store the project text


def test_chat_no_project_sends_nothing_extra(repo, requests):
    (repo / "KUNJI.md").write_text("Project rule: be terse.")
    session = _session(no_history=True, no_project=True)

    assert session.send("hi")

    assert "terse" not in _system_of(requests[0])


def test_the_file_counts_toward_the_conversation_size(repo):
    (repo / "KUNJI.md").write_text("word " * 400)
    with_file = _session().conversation_tokens()
    without = _session(no_project=True).conversation_tokens()
    assert with_file > without


def test_header_names_the_file_and_its_size(repo, console_at):
    (repo / "KUNJI.md").write_text("word " * 600)
    console = console_at(80)

    _session().header()

    out = console.export_text(styles=False, clear=False)
    assert "using KUNJI.md (" in out
    assert "tokens)" in out


def test_header_is_silent_without_a_file(repo, console_at):
    console = console_at(80)
    _session().header()
    assert "using KUNJI.md" not in console.export_text(styles=False, clear=False)


@pytest.mark.parametrize("width", [40, 80, 200])
def test_context_command_prints_what_was_loaded(repo, console_at, width):
    (repo / "KUNJI.md").write_text("Prefer small functions.")
    console = console_at(width)

    _session().cmd_context("")

    out = console.export_text(styles=False, clear=False)
    assert "Prefer small functions." in out
    assert "KUNJI.md" in out


def test_context_command_when_nothing_is_loaded(repo, console_at):
    console = console_at(80)
    _session().cmd_context("")
    assert "No project instructions" in console.export_text(styles=False, clear=False)


def test_chat_command_accepts_no_project(repo, monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "require_interactive", lambda *a, **k: None)
    monkeypatch.setattr(ChatSession, "run", lambda self: seen.append(self.project))
    (repo / "KUNJI.md").write_text("rules")
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    cfg.save()

    assert runner.invoke(app, ["chat"]).exit_code == 0
    assert runner.invoke(app, ["chat", "--no-project"]).exit_code == 0

    assert seen[0] is not None and seen[1] is None

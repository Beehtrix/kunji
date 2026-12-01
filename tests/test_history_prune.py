"""kunji history prune --older-than, and the chat.keep_days startup clean-up."""

import json
import time

import pytest
from typer.testing import CliRunner

import kunji.cli as cli
from kunji import history
from kunji.cli import app
from kunji.config import Config, ConfigError, validate_setting
from kunji.history import HistoryError

runner = CliRunner()
DAY = 86400


def make_chat(age_days: float, user: str = "hello") -> history.ChatRecord:
    """Save a chat whose last activity was `age_days` ago."""
    record = history.new_record("ollama:llama")
    record.messages = [{"role": "user", "content": user}]
    history.save(record)
    path = history.chats_dir() / f"{record.id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["updated"] = time.time() - age_days * DAY
    data["created"] = data["updated"] - 100 * DAY  # created long ago, used recently or not
    path.write_text(json.dumps(data), encoding="utf-8")
    return history.find(record.id)


def ids() -> set[str]:
    return {r.id for r in history.list_all()}


@pytest.mark.parametrize(
    ("text", "days"),
    [("7d", 7), ("4w", 28), ("6m", 180), ("1y", 365), (" 30D ", 30), ("12m", 360)],
)
def test_parse_duration(text, days):
    assert history.parse_duration(text) == days * DAY


@pytest.mark.parametrize("text", ["", "30", "d", "0d", "-5d", "1.5d", "3h", "10x", "d7", "7 d x"])
def test_parse_duration_rejects(text):
    with pytest.raises(HistoryError) as exc:
        history.parse_duration(text)
    assert "4w" in exc.value.hint


def test_older_than_uses_last_activity_not_creation():
    old = make_chat(60)
    recent = make_chat(2)  # created 102 days ago, used 2 days ago
    assert [r.id for r in history.older_than(30 * DAY)] == [old.id]
    assert recent.id not in {r.id for r in history.older_than(30 * DAY)}


def test_prompt_yes_deletes(monkeypatch):
    old, new = make_chat(45), make_chat(5)
    monkeypatch.setattr(cli, "require_interactive", lambda *a, **k: None)
    monkeypatch.setattr("kunji.ui.input.confirm", lambda *a, **k: True)
    result = runner.invoke(app, ["history", "prune", "--older-than", "30d"])
    assert result.exit_code == 0, result.output
    assert "1 saved chat with no activity for 30d" in result.output
    assert ids() == {new.id}
    assert old.id not in ids()


def test_prompt_no_keeps_everything(monkeypatch):
    make_chat(45)
    make_chat(5)
    monkeypatch.setattr(cli, "require_interactive", lambda *a, **k: None)
    monkeypatch.setattr("kunji.ui.input.confirm", lambda *a, **k: False)
    result = runner.invoke(app, ["history", "prune", "--older-than", "30d"])
    assert result.exit_code == 1
    assert len(ids()) == 2


def test_yes_skips_prompt():
    gone, mid, keep = make_chat(200), make_chat(100), make_chat(10)
    result = runner.invoke(app, ["history", "prune", "--older-than", "6m", "--yes"])
    assert result.exit_code == 0, result.output
    assert ids() == {mid.id, keep.id}  # 6m = 180 days; only the 200-day chat goes
    assert gone.id not in ids()


def test_yes_removes_all_matching():
    make_chat(200)
    make_chat(100)
    keep = make_chat(10)
    assert runner.invoke(app, ["history", "prune", "--older-than", "4w", "-y"]).exit_code == 0
    assert ids() == {keep.id}


def test_non_interactive_without_yes_aborts_safely():
    make_chat(45)
    result = runner.invoke(app, ["history", "prune", "--older-than", "30d"])
    assert result.exit_code == 2
    assert "--yes" in result.output
    assert len(ids()) == 1


def test_nothing_to_prune():
    make_chat(3)
    result = runner.invoke(app, ["history", "prune", "--older-than", "30d"])
    assert result.exit_code == 0
    assert "No chats older than 30d." in result.output
    assert len(ids()) == 1


def test_no_chats_at_all():
    result = runner.invoke(app, ["history", "prune", "--older-than", "1y", "--yes"])
    assert result.exit_code == 0
    assert "No chats older than 1y." in result.output


@pytest.mark.parametrize("bad", ["0d", "-3d", "30", "5h", "abc"])
def test_bad_duration_errors_and_deletes_nothing(bad):
    make_chat(500)
    result = runner.invoke(app, ["history", "prune", "--older-than", bad, "--yes"])
    assert result.exit_code == 2
    assert "1y" in result.output
    assert len(ids()) == 1


def test_older_than_is_required():
    assert runner.invoke(app, ["history", "prune"]).exit_code == 2


# chat.keep_days ---------------------------------------------------------------------


def test_keep_days_default_is_off():
    assert Config.load().keep_days == 0
    old = make_chat(900)
    assert history.auto_prune(Config.load().keep_days) == 0
    assert ids() == {old.id}


def test_auto_prune_on_removes_old_and_spares_kept():
    old, resumed, new = make_chat(100), make_chat(100), make_chat(1)
    assert history.auto_prune(30, keep=[resumed.id]) == 1
    assert ids() == {resumed.id, new.id}
    assert old.id not in ids()


@pytest.mark.parametrize("value", ["1.5", "true", "abc"])
def test_set_invalid_keep_days_rejected(value):
    result = runner.invoke(app, ["config", "set", "chat.keep_days", value])
    assert result.exit_code == 2
    assert "chat.keep_days" in result.output
    assert Config.load().keep_days == 0


def test_set_valid_keep_days():
    assert runner.invoke(app, ["config", "set", "chat.keep_days", "90"]).exit_code == 0
    assert Config.load().keep_days == 90
    assert runner.invoke(app, ["config", "set", "chat.keep_days", "0"]).exit_code == 0
    assert Config.load().keep_days == 0


def test_validate_setting_keep_days():
    validate_setting("chat.keep_days", 0)
    validate_setting("chat.keep_days", 30)
    for bad in (-1, 2.5, True, "30"):
        with pytest.raises(ConfigError):
            validate_setting("chat.keep_days", bad)


def test_invalid_keep_days_in_file_means_off():
    cfg = Config.load()
    cfg.set("chat.keep_days", "soon")
    assert cfg.keep_days == 0
    cfg.set("chat.keep_days", -4)
    assert cfg.keep_days == 0


def test_chat_startup_prunes_with_one_dim_line(monkeypatch):
    from kunji.chat import ChatSession

    old = make_chat(100)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    cfg.set("chat.keep_days", 30)
    cfg.save()
    monkeypatch.setattr(cli, "require_interactive", lambda *a, **k: None)
    monkeypatch.setattr(ChatSession, "run", lambda self: None)
    result = runner.invoke(app, ["chat"])
    assert result.exit_code == 0, result.output
    assert "Removed 1 saved chat older than 30 days" in result.output
    assert old.id not in ids()


def test_chat_resume_of_old_chat_is_not_pruned(monkeypatch):
    from kunji.chat import ChatSession

    old = make_chat(100)
    cfg = Config.load()
    cfg.set("chat.keep_days", 30)
    cfg.save()
    monkeypatch.setattr(cli, "require_interactive", lambda *a, **k: None)
    monkeypatch.setattr(ChatSession, "run", lambda self: None)
    result = runner.invoke(app, ["chat", "--resume", old.id])
    assert result.exit_code == 0, result.output
    assert ids() == {old.id}


def test_version_does_not_prune():
    old = make_chat(100)
    cfg = Config.load()
    cfg.set("chat.keep_days", 30)
    cfg.save()
    assert runner.invoke(app, ["--version"]).exit_code == 0
    assert ids() == {old.id}

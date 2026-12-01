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
    assert [s.record.id for s in history.older_than(30 * DAY)] == [old.id]
    assert recent.id not in {s.record.id for s in history.older_than(30 * DAY)}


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


@pytest.mark.parametrize("raw", ['"soon"', "-4", "2.5", "true"])
def test_invalid_keep_days_in_file_means_off(raw):
    path = Config.load().path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"[chat]\nkeep_days = {raw}\n", encoding="utf-8")
    cfg = Config.load()
    assert cfg.get("chat.keep_days") != 0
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


# Safety and review fixes -----------------------------------------------------------


def test_prune_deletes_listed_file_not_path_from_id(tmp_path):
    victim = tmp_path / "victim.json"
    victim.write_text("keep me")
    bad = history.chats_dir() / "crafted.json"
    bad.parent.mkdir(parents=True, exist_ok=True)
    old = time.time() - 100 * DAY
    bad.write_text(
        json.dumps({"id": f"../../{tmp_path.name}/victim", "model": "m", "updated": old}),
        encoding="utf-8",
    )
    result = history.prune(history.older_than(30 * DAY))
    assert result.deleted == 1
    assert not bad.exists()
    assert victim.read_text() == "keep me"


def test_prune_rejects_path_outside_chats(tmp_path):
    outside = tmp_path / "x.json"
    outside.write_text("{}")
    stale = history.Stale(outside, history.ChatRecord(id="x", model="m"), time.time())
    result = history.prune([stale])
    assert result.deleted == 0 and len(result.failed) == 1
    assert outside.exists()


def test_prune_skips_chat_saved_after_listing():
    chat = make_chat(100)
    listed = history.older_than(30 * DAY)
    assert [s.record.id for s in listed] == [chat.id]
    fresh = history.find(chat.id)
    history.save(fresh)  # another kunji session saves it now
    result = history.prune(listed)
    assert (result.deleted, result.skipped) == (0, 1)
    assert ids() == {chat.id}


def test_cli_deletes_only_chats_shown_in_prompt(monkeypatch):
    shown = make_chat(45)
    monkeypatch.setattr(cli, "require_interactive", lambda *a, **k: None)

    def confirm(*a, **k):
        make_chat(46)  # becomes old enough while the prompt is open
        return True

    monkeypatch.setattr("kunji.ui.input.confirm", confirm)
    result = runner.invoke(app, ["history", "prune", "--older-than", "30d"])
    assert result.exit_code == 0, result.output
    assert shown.id not in ids()
    assert len(ids()) == 1


def test_manual_prune_reports_failures_and_exits_nonzero(monkeypatch):
    from pathlib import Path

    stuck, other = make_chat(60), make_chat(61)
    real = Path.unlink

    def unlink(self, *a, **k):
        if self.stem == stuck.id:
            raise PermissionError(13, "Permission denied")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", unlink)
    result = runner.invoke(app, ["history", "prune", "--older-than", "30d", "--yes"])
    assert result.exit_code == 1
    assert "Deleted 1 chat" in result.output
    assert "Couldn't delete 1 chat" in result.output
    assert "Permission denied" in result.output
    assert ids() == {stuck.id}
    assert other.id not in ids()


def corrupt_after_listing(monkeypatch, chat):
    real = history.older_than

    def listed(*a, **k):
        found = real(*a, **k)
        for s in found:
            if s.record.id == chat.id:
                s.path.write_text("{not json", encoding="utf-8")
        return found

    monkeypatch.setattr(history, "older_than", listed)


def test_manual_prune_reports_chat_that_became_unreadable(monkeypatch):
    broken, other = make_chat(60), make_chat(61)
    corrupt_after_listing(monkeypatch, broken)
    result = runner.invoke(app, ["history", "prune", "--older-than", "30d", "--yes"])
    assert result.exit_code == 1
    assert "Couldn't delete 1 chat" in result.output
    assert "could not read chat" in result.output
    assert "changed while pruning" not in result.output
    assert (history.chats_dir() / f"{broken.id}.json").exists()
    assert other.id not in ids()


def test_prune_ignores_chat_deleted_after_listing():
    chat = make_chat(100)
    listed = history.older_than(30 * DAY)
    listed[0].path.unlink()
    result = history.prune(listed)
    assert (result.deleted, result.skipped, result.failed) == (0, 1, [])
    assert chat.id not in ids()


def test_auto_prune_is_silent_on_unreadable_chat(monkeypatch):
    chat = make_chat(60)
    corrupt_after_listing(monkeypatch, chat)
    assert history.auto_prune(30) == 0


def test_auto_prune_is_silent_on_unlink_errors(monkeypatch):
    from pathlib import Path

    make_chat(60)

    def unlink(self, *a, **k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "unlink", unlink)
    assert history.auto_prune(30) == 0
    assert len(ids()) == 1


@pytest.mark.parametrize("text", ["999999999999y", "99999999999999999999999d", "101y", "36501d"])
def test_huge_durations_rejected(text):
    with pytest.raises(HistoryError) as exc:
        history.parse_duration(text)
    assert "100 years" in str(exc.value)
    result = runner.invoke(app, ["history", "prune", "--older-than", text, "--yes"])
    assert result.exit_code == 2


def test_hundred_years_accepted():
    assert history.parse_duration("100y") == 36500 * DAY


# Menu --------------------------------------------------------------------------------


def _menu(monkeypatch, picks, cfg_days=30):
    import kunji.home as home

    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    cfg.set("chat.keep_days", cfg_days)
    cfg.save()
    seen = iter(picks)
    monkeypatch.setattr(home, "select", lambda *a, **k: next(seen))
    monkeypatch.setattr(home.upgrade, "notice", lambda cfg: "")
    monkeypatch.setattr(home.upgrade, "available", lambda cfg: None)
    monkeypatch.setattr(home.checkin, "check_updates_in_background", lambda cfg: None)
    return home, None


def test_menu_startup_prunes_old_chat_on_exit(monkeypatch):
    old = make_chat(100)
    fresh = make_chat(1)
    home, cfg = _menu(monkeypatch, [home_exit()])
    home.Home().run()
    assert ids() == {fresh.id}
    assert old.id not in ids()


def home_exit():
    import kunji.home as home

    return home.EXIT


def test_menu_continue_last_never_prunes_that_chat(monkeypatch):
    only = make_chat(100)
    home, cfg = _menu(monkeypatch, ["continue", home_exit()])
    opened = []
    monkeypatch.setattr(
        home.Home, "_chat", lambda self, record=None: opened.append((record, ids()))
    )
    home.Home().run()
    assert opened[0][0].id == only.id
    assert only.id in opened[0][1]  # still on disk when the chat opened


def test_menu_saved_chat_picker_not_pruned_before_choice(monkeypatch):
    old = make_chat(100)
    home, cfg = _menu(monkeypatch, ["history", old.id, "open", home_exit()])
    seen = []
    monkeypatch.setattr(home.Home, "_chat", lambda self, record=None: seen.append(record.id))
    home.Home().run()
    assert seen == [old.id]


def test_raising_prune_does_not_stop_menu(monkeypatch):
    make_chat(100)
    home, cfg = _menu(monkeypatch, [home_exit()])

    def boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(history, "prune", boom)
    home.Home().run()  # must return normally


def test_raising_prune_does_not_stop_chat(monkeypatch):
    from kunji.chat import ChatSession

    make_chat(100)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    cfg.set("chat.keep_days", 30)
    cfg.save()
    started = []
    monkeypatch.setattr(cli, "require_interactive", lambda *a, **k: None)
    monkeypatch.setattr(ChatSession, "run", lambda self: started.append(True))
    monkeypatch.setattr(history, "prune", lambda *a, **k: 1 / 0)
    result = runner.invoke(app, ["chat"])
    assert result.exit_code == 0, result.output
    assert started == [True]

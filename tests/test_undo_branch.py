"""/undo, /branch and `kunji history show` for branched chats. The provider is always mocked."""

import json

import httpx
import pytest
from typer.testing import CliRunner

import kunji.engine as engine
from kunji import history, usage
from kunji.chat import ChatSession
from kunji.cli import app
from kunji.config import Config, data_dir
from kunji.providers import Message

runner = CliRunner()


@pytest.fixture
def fake_provider(monkeypatch):
    count = {"n": 0}

    def handler(request):
        count["n"] += 1
        body = (
            'data: {"choices":[{"delta":{"content":"answer ' + str(count["n"]) + '"}}]}\n\n'
            'data: {"usage":{"prompt_tokens":10,"completion_tokens":5},"choices":[]}\n\n'
            "data: [DONE]\n\n"
        )
        return httpx.Response(200, content=body.encode())

    real = engine.make_provider
    monkeypatch.setattr(
        engine,
        "make_provider",
        lambda spec, **kw: real(spec, transport=httpx.MockTransport(handler)),
    )
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    cfg.set("chat.history", True)
    cfg.save()


def _session(**kw):
    return ChatSession(Config.load(), **kw)


def _texts(session):
    return [m.content for m in session.messages]


def _ledger():
    path = usage.ledger_path()
    return path.read_bytes() if path.exists() else b""


def test_undo_removes_last_turn_and_updates_file(fake_provider, console_at):
    console = console_at(100)
    session = _session()
    session.send("q1")
    session.send("q2")
    assert len(session.messages) == 4
    session.command("/undo")
    assert _texts(session) == ["q1", "answer 1"]
    saved = history.find(session.record.id)
    assert [m["content"] for m in saved.messages] == ["q1", "answer 1"]
    assert "not refunded" in console.export_text()


def test_undo_repeats_then_reports_nothing_left(fake_provider, console_at):
    console = console_at(100)
    session = _session()
    session.send("q1")
    session.send("q2")
    session.command("/undo")
    session.command("/undo")
    assert session.messages == []
    assert history.find(session.record.id).messages == []  # file matches the screen
    session.command("/undo")  # empty chat
    assert "Nothing to undo yet." in console.export_text()
    assert session.messages == []


def test_undo_on_fresh_chat_is_harmless(fake_provider, console_at):
    console = console_at(100)
    session = _session()
    session.command("/undo")
    assert "Nothing to undo yet." in console.export_text()
    assert history.list_all() == []


def test_undo_does_not_touch_the_usage_ledger(fake_provider):
    session = _session()
    session.send("q1")
    before = _ledger()
    cost, turns = session.session_cost, session.turns
    assert before  # the answer was recorded
    session.command("/undo")
    assert _ledger() == before
    assert (session.session_cost, session.turns) == (cost, turns)


def test_undo_then_continue_saves_into_the_same_chat(fake_provider):
    session = _session()
    session.send("q1")
    chat_id = session.record.id
    session.command("/undo")
    session.send("other")
    saved = history.find(chat_id)
    assert [m["content"] for m in saved.messages][0] == "other"
    assert len(saved.messages) == 2
    assert len(history.list_all()) == 1


def test_undo_drops_meta_with_the_message(fake_provider):
    session = _session()
    session.send("q1")
    session.send("q2")
    assert session.messages[-1].meta
    session.command("/undo")
    raw = json.loads((data_dir() / "chats" / f"{session.record.id}.json").read_text("utf-8"))
    assert len(raw["messages"]) == 2
    assert raw["messages"][1]["meta"]["model"]


def test_undo_resets_token_count_and_edit_draft_but_keeps_pending(fake_provider, tmp_path):
    session = _session()
    session.send("q1")
    session.send("q2")
    assert session.known_tokens is not None
    session.edit_draft = (session.messages[2], "draft")
    attached = tmp_path / "note.txt"
    attached.write_text("hello", encoding="utf-8")
    session.command(f"/file {attached}")
    session.command("/undo")
    assert session.known_tokens is None and session.known_messages == 0
    assert session.edit_draft is None
    assert len(session.pending) == 1
    # a later estimate counts only what is left
    assert session.conversation_tokens() < 100


def test_undo_keeps_edit_draft_for_a_message_that_stays(fake_provider):
    session = _session()
    session.send("q1")
    session.send("q2")
    draft = (session.messages[0], "draft")
    session.edit_draft = draft
    session.command("/undo")
    assert session.edit_draft is draft


def test_undo_in_a_private_chat_works_in_memory(fake_provider):
    session = _session(no_history=True)
    session.send("q1")
    session.command("/undo")
    assert session.messages == []
    assert history.list_all() == []


def test_branch_copies_chat_and_continues_in_the_copy(fake_provider, console_at):
    console = console_at(100)
    session = _session()
    session.send("q1")
    original = session.record.id
    session.command("/branch")
    branch = session.record
    assert branch.id != original
    assert (branch.parent_id, branch.branch_at) == (original, 2)
    assert [m["content"] for m in history.find(branch.id).messages] == ["q1", "answer 1"]
    assert str(original) in console.export_text()
    session.send("q2")
    assert len(history.find(branch.id).messages) == 4
    parent = history.find(original)
    assert [m["content"] for m in parent.messages] == ["q1", "answer 1"]
    assert parent.parent_id is None


def test_branch_keeps_answer_meta_in_both_chats(fake_provider):
    session = _session()
    session.send("q1")
    session.command("/branch")
    for chat in history.list_all():
        assert chat.messages[1]["meta"]["model"]


def test_branch_after_undo_then_resume_the_branch(fake_provider):
    session = _session()
    session.send("q1")
    session.send("q2")
    session.command("/undo")
    session.command("/branch")
    branch_id = session.record.id
    resumed = _session(resume=history.find(branch_id))
    assert _texts(resumed) == ["q1", "answer 1"]
    assert resumed.record.parent_id == session.record.parent_id
    resumed.send("q3")
    assert len(history.find(branch_id).messages) == 4


def test_undo_below_the_branch_point_lowers_branch_at(fake_provider):
    session = _session()
    session.send("q1")
    session.command("/branch")
    session.command("/undo")
    assert session.record.branch_at == 0
    assert history.find(session.record.id).branch_at == 0


def test_branch_on_empty_chat_does_nothing(fake_provider, console_at):
    console = console_at(100)
    session = _session()
    session.command("/branch")
    assert "Nothing to branch yet." in console.export_text()
    assert history.list_all() == []


def test_branch_refuses_in_a_private_chat(fake_provider, console_at):
    console = console_at(100)
    session = _session(no_history=True)
    session.send("q1")
    session.command("/branch")
    assert "Can't branch a private chat" in " ".join(console.export_text().split())
    assert session.record is None
    assert history.list_all() == []


def test_branch_refuses_when_history_is_off(fake_provider, console_at):
    console = console_at(100)
    cfg = Config.load()
    cfg.set("chat.history", False)
    cfg.save()
    session = _session()
    session.send("q1")
    session.command("/branch")
    assert "turned off" in " ".join(console.export_text().split())
    assert history.list_all() == []


def test_old_chat_file_without_branch_fields_still_loads(fake_provider):
    folder = data_dir() / "chats"
    folder.mkdir(parents=True)
    (folder / "abc123.json").write_text(
        json.dumps(
            {
                "id": "abc123",
                "model": "ollama:llama",
                "created": 1.0,
                "updated": 2.0,
                "title": "old chat",
                "system": "",
                "messages": [
                    {"role": "user", "content": "hi"},
                    {"role": "assistant", "content": "hello"},
                ],
            }
        ),
        encoding="utf-8",
    )
    record = history.find("abc123")
    assert (record.parent_id, record.branch_at) == (None, None)
    session = _session(resume=record)
    session.command("/undo")
    saved = json.loads((folder / "abc123.json").read_text("utf-8"))
    assert saved["messages"] == []
    assert saved["parent_id"] is None
    session.messages.append(Message("user", "again"))
    session.command("/branch")
    assert session.record.parent_id == "abc123"


@pytest.mark.parametrize("width", [40, 80, 200])
def test_history_show_names_the_parent(fake_provider, console_at, width):
    session = _session()
    session.send("q1")
    parent = session.record.id
    session.command("/branch")
    child = session.record.id
    console = console_at(width)
    result = runner.invoke(app, ["history", "show", child])
    assert result.exit_code == 0, result.output
    text = " ".join((console.export_text() + result.output).split())
    assert f"Branched from chat {parent} after message 2" in text
    console = console_at(width)
    runner.invoke(app, ["history", "show", parent])
    assert "Branched from" not in " ".join((console.export_text()).split())


def test_history_show_when_parent_was_deleted(fake_provider, console_at):
    session = _session()
    session.send("q1")
    parent = session.record.id
    session.command("/branch")
    history.delete(parent)
    console = console_at(100)
    result = runner.invoke(app, ["history", "show", session.record.id])
    assert "has been deleted" in " ".join((console.export_text() + result.output).split())


def test_branch_stays_put_when_the_original_cannot_be_saved(fake_provider, console_at, monkeypatch):
    console = console_at(100)
    session = _session()
    session.send("q1")
    original = session.record
    monkeypatch.setattr(history, "atomic_write", _full_disk)
    session.command("/branch")
    assert session.record is original
    assert "Could not branch" in console.export_text()


def test_branch_stays_in_original_when_the_branch_cannot_be_saved(
    fake_provider, console_at, monkeypatch
):
    console = console_at(100)
    session = _session()
    session.send("q1")
    original = session.record
    real = history.atomic_write
    calls = {"n": 0}

    def second_write_fails(path, data):
        calls["n"] += 1
        if calls["n"] > 1:
            raise OSError("No space left on device")
        real(path, data)

    monkeypatch.setattr(history, "atomic_write", second_write_fails)
    session.command("/branch")
    assert session.record is original
    assert "Could not branch" in console.export_text()
    assert [r.id for r in history.list_all()] == [original.id]


def _full_disk(path, data):
    raise OSError("No space left on device")

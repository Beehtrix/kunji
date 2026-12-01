"""Per-answer details (model, tokens, cost, time) saved with a chat."""

import json

import httpx
import pytest
from typer.testing import CliRunner

import kunji.cli as cli
import kunji.engine as engine
from kunji import history
from kunji.chat import ChatSession
from kunji.cli import app
from kunji.config import Config

runner = CliRunner()

OLD_CHAT = {
    "id": "abc123",
    "model": "ollama:llama",
    "created": 1700000000.0,
    "updated": 1700000100.0,
    "title": "Old chat",
    "system": "",
    "messages": [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi there"},
    ],
}

META = {
    "model": "openai:gpt-4o",
    "input_tokens": 1200,
    "output_tokens": 34,
    "cost_usd": 0.0123,
    "elapsed": 2.5,
}


def write(data: dict) -> None:
    folder = history.chats_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{data['id']}.json").write_text(json.dumps(data), encoding="utf-8")


def test_old_chat_file_loads_and_exports_without_meta():
    write(OLD_CHAT)
    record = history.find("abc123")
    assert record.messages == OLD_CHAT["messages"]
    md = history.to_markdown(record)
    assert "hi there" in md and "<sub>" not in md
    result = runner.invoke(app, ["history", "show", "abc123"])
    assert result.exit_code == 0 and "hi there" in result.output
    assert runner.invoke(app, ["history", "prune", "--older-than", "1d", "--yes"]).exit_code == 0


def test_export_and_show_include_meta():
    data = dict(OLD_CHAT, id="def456")
    data["messages"] = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi there", "meta": META},
    ]
    write(data)
    md = history.to_markdown(history.find("def456"))
    assert "<sub>openai:gpt-4o · 1,200 in · 34 out · $0.01 · 2.5s</sub>" in md
    shown = runner.invoke(app, ["history", "show", "def456"]).output.replace("\u00a0", " ")
    assert "openai:gpt-4o" in shown and "1,200 in" in shown and "2.5s" in shown


def test_meta_text_unknown_cost_estimated_and_garbage():
    line = history.answer_meta_text(
        {"model": "m", "input_tokens": 5, "output_tokens": 6, "cost_usd": None, "estimated": True}
    )
    assert line == "m · ~5 in · ~6 out · cost unknown"
    assert history.answer_meta_text(None) == ""
    assert history.answer_meta_text("junk") == ""
    assert history.answer_meta_text({"cost_usd": "x", "elapsed": True}) == ""


@pytest.fixture
def session(monkeypatch):
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        return httpx.Response(
            200, content=b'data: {"choices":[{"delta":{"content":"hi!"}}]}\n\ndata: [DONE]\n\n'
        )

    real = engine.make_provider
    monkeypatch.setattr(
        engine,
        "make_provider",
        lambda spec, **kw: real(spec, transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(cli, "require_interactive", lambda *a, **k: None)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    cfg.save()
    return cfg, sent


def test_chat_saves_meta_and_resume_sends_only_role_and_content(session):
    cfg, sent = session
    chat = ChatSession(cfg)
    chat.send("hello")
    saved = history.find(chat.record.id).messages
    assert "meta" not in saved[0]
    assert saved[1]["meta"]["model"] == "ollama:llama"
    assert saved[1]["meta"]["elapsed"] >= 0
    assert "input_tokens" in saved[1]["meta"] and "cost_usd" in saved[1]["meta"]

    resumed = ChatSession(cfg, resume=history.find(chat.record.id))
    assert resumed.messages[1].meta == saved[1]["meta"]
    resumed.send("again")
    assert sent[-1]["messages"][:3] == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi!"},
        {"role": "user", "content": "again"},
    ]
    assert all(set(m) == {"role", "content"} for m in sent[-1]["messages"])
    assert set(history.find(chat.record.id).messages[0]) == {"role", "content"}


def test_retry_replaces_answer_meta(session):
    cfg, _ = session
    chat = ChatSession(cfg)
    chat.send("hello")
    chat.cmd_retry("")
    saved = history.find(chat.record.id).messages
    assert [m["role"] for m in saved] == ["user", "assistant"]
    assert saved[1]["meta"]["model"] == "ollama:llama"


@pytest.mark.parametrize("width", [40, 60, 80, 120, 200])
def test_show_answer_details_readable_at_every_width(console_at, monkeypatch, width):
    model = "fireworks:accounts/fireworks/models/glm-5p3-flash"
    data = dict(OLD_CHAT, id="wide01", model=model)
    data["messages"] = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi there", "meta": dict(META, model=model)},
    ]
    write(data)
    console = console_at(width)
    monkeypatch.setattr(cli, "console", console)
    cli.history_show("wide01")
    lines = console.export_text().splitlines()
    assert all(len(line) <= width for line in lines)
    flat = " ".join(" ".join(lines).replace("\u00a0", " ").split())
    for part in ("1,200 in", "34 out", "$0.01", "2.5s"):
        assert part in flat
    # a name longer than the row (40 columns) breaks mid-word, but no character is lost
    assert model in flat.replace(" ", "")
    # every wrapped row of the details stays indented
    start = next(i for i, line in enumerate(lines) if line.strip() == "hi there")
    rows = [line.rstrip() for line in lines[start + 1 :] if line.strip()]
    assert rows and all(row.startswith("  ") for row in rows)

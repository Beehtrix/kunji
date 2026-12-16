"""Image attachments: detection, limits, request formats, history references, no-vision errors."""

import base64
import hashlib
import json
import time

import httpx
import pytest

from kunji import attachments, catalog, checkin, engine, history
from kunji.attachments import AttachmentError
from kunji.chat import ChatSession
from kunji.cli import combine, combine_parts
from kunji.config import Config, cache_dir
from kunji.engine import TurnResult
from kunji.providers import BUILTIN, ImagePart, Message, ProviderError, make_provider
from kunji.providers.base import Usage

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x01" * 20
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 20
GIF = b"GIF89a" + b"\x00" * 20
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 20


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-123456")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-123456")
    monkeypatch.setattr(checkin, "check_updates_in_background", lambda cfg: None)


def _file(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def _part(data=PNG, name="shot.png", media="image/png"):
    return ImagePart(name, media, len(data), hashlib.sha256(data).hexdigest(), data)


def sse(*events):
    lines = []
    for e in events:
        lines.append("data: " + (e if isinstance(e, str) else json.dumps(e)))
        lines.append("")
    return ("\n".join(lines) + "\n").encode()


# Detection and limits -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "media"),
    [(PNG, "image/png"), (JPEG, "image/jpeg"), (GIF, "image/gif"), (WEBP, "image/webp")],
)
def test_detects_by_magic_bytes_not_extension(tmp_path, data, media):
    item = attachments.load(_file(tmp_path, "whatever.txt", data))
    assert item.image is not None
    assert item.image.media_type == media
    assert item.image.data == data
    assert item.image.sha256 == hashlib.sha256(data).hexdigest()
    assert item.text == ""


def test_png_extension_with_text_inside_is_text(tmp_path):
    item = attachments.load(_file(tmp_path, "notes.png", b"just words"))
    assert item.image is None and item.text == "just words"


def test_riff_that_is_not_webp_is_not_an_image(tmp_path):
    with pytest.raises(AttachmentError, match="binary"):
        attachments.load(_file(tmp_path, "a.webp", b"RIFF\x00\x00\x00\x00WAVEfmt \x00\x00"))


BMP = (
    b"BM"
    + (30).to_bytes(4, "little")
    + b"\0\0\0\0"
    + b"\x1a\0\0\0"
    + (12).to_bytes(4, "little")
    + b"\0" * 12
)


@pytest.mark.parametrize(("head", "kind"), [(BMP, "BMP"), (b"%PDF-1.7\0\0", "PDF")])
def test_other_binary_formats_name_the_supported_ones(tmp_path, head, kind):
    with pytest.raises(AttachmentError) as info:
        attachments.load(_file(tmp_path, "x.bin", head))
    assert kind in str(info.value) and "PNG, JPEG, WebP and GIF" in str(info.value)


def test_image_over_limit_is_refused_with_size(tmp_path):
    big = PNG + b"\x00" * attachments.MAX_IMAGE_BYTES
    with pytest.raises(AttachmentError) as info:
        attachments.load(_file(tmp_path, "big.png", big))
    assert "5.0 MB" in str(info.value) and "up to 5 MB" in str(info.value)


def test_image_just_under_the_text_limit_rules_still_loads(tmp_path):
    # far above the 200 KB text limit, which must not apply to images
    item = attachments.load(_file(tmp_path, "m.png", PNG + b"\x00" * 1_000_000))
    assert item.image is not None


def test_too_many_images_and_total_size(tmp_path):
    one = attachments.load(_file(tmp_path, "a.png", PNG))
    with pytest.raises(AttachmentError, match="At most 10 images"):
        attachments.check_total([one] * 11)
    fat_image = ImagePart("a.png", "image/png", 8_000_000, "x", PNG)
    fat = attachments.Attachment(one.path, "", 8_000_000, fat_image)
    with pytest.raises(AttachmentError, match="images add up to 16 MB"):
        attachments.check_total([fat, fat])


def test_image_bytes_do_not_count_toward_text_total(tmp_path):
    fat = attachments.Attachment(tmp_path / "a.png", "", 4_900_000, _part())
    attachments.check_total([fat, fat, fat])  # 14.7 MB of images, under the image limit


def test_text_rendering_skips_images(tmp_path):
    items = attachments.load_many([_file(tmp_path, "a.png", PNG), _file(tmp_path, "n.txt", b"hi")])
    out = attachments.with_files("q", items)
    assert "n.txt" in out and "a.png" not in out and "\x89" not in out
    assert attachments.with_files("q", items[:1]) == "q"
    assert attachments.with_files("", items[:1]) == ""


def test_combine_parts_returns_images_and_text_only_combine_unchanged(tmp_path):
    img, txt = _file(tmp_path, "a.png", PNG), _file(tmp_path, "n.txt", b"hi")
    content, images = combine_parts("what?", "", [img, txt])
    assert "n.txt" in content and [i.media_type for i in images] == ["image/png"]
    assert combine("what?", "", [img]) == "what?"


# Request formats ----------------------------------------------------------------------------


def test_openai_compat_sends_image_url_data_url_parts():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            content=sse(
                {"choices": [{"delta": {"content": "a cat"}}]},
                {"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 3}},
                "[DONE]",
            ),
        )

    p = make_provider(BUILTIN["openai"], api_key="sk-test", transport=httpx.MockTransport(handler))
    events = list(p.stream("gpt-x", [Message("user", "what is it?", images=[_part()])]))
    content = seen["body"]["messages"][0]["content"]
    url = "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert content == [
        {"type": "image_url", "image_url": {"url": url}},
        {"type": "text", "text": "what is it?"},
    ]
    assert [e.text for e in events if e.text] == ["a cat"]
    assert [e.usage.input_tokens for e in events if e.usage] == [900]


def test_openai_compat_text_only_message_stays_a_plain_string():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=sse("[DONE]"))

    p = make_provider(BUILTIN["groq"], api_key="k", transport=httpx.MockTransport(handler))
    list(p.stream("m", [Message("user", "hi"), Message("assistant", "yo")]))
    assert [m["content"] for m in seen["body"]["messages"]] == ["hi", "yo"]


def test_anthropic_sends_base64_image_blocks_before_text():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            content=sse(
                {"type": "message_start", "message": {"usage": {"input_tokens": 1500}}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ok"}},
                {"type": "message_delta", "usage": {"output_tokens": 2}},
                {"type": "message_stop"},
            ),
        )

    p = make_provider(BUILTIN["anthropic"], api_key="k", transport=httpx.MockTransport(handler))
    pics = [_part(), _part(JPEG, "b.jpg", "image/jpeg")]
    events = list(p.stream("claude-x", [Message("user", "compare", images=pics)]))
    content = seen["body"]["messages"][0]["content"]
    assert content[0] == {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": base64.b64encode(PNG).decode(),
        },
    }
    assert content[1]["source"]["media_type"] == "image/jpeg"
    assert content[2] == {"type": "text", "text": "compare"}
    assert [e.usage.input_tokens for e in events if e.usage] == [1500]


def test_image_only_message_has_no_empty_text_part():
    provider = make_provider(BUILTIN["anthropic"], api_key="k")
    blocks = provider._content(Message("user", "", images=[_part()]))
    assert [b["type"] for b in blocks] == ["image"]
    openai = make_provider(BUILTIN["openai"], api_key="k")
    assert [b["type"] for b in openai._content(Message("user", "", images=[_part()]))] == [
        "image_url"
    ]


def test_reference_without_data_is_not_sent_but_is_mentioned():
    ref = ImagePart.from_ref(_part().to_ref())
    msg = Message("user", "see below", images=[ref])
    assert msg.sent_images() == []
    assert msg.wire_text() == "see below\n[Image attachment not re-sent: shot.png]"
    p = make_provider(BUILTIN["anthropic"], api_key="k")
    assert p._content(msg) == msg.wire_text()


# Usage and cost -----------------------------------------------------------------------------


def test_estimate_counts_images_when_provider_reports_no_usage():
    def handler(request):
        return httpx.Response(200, content=sse({"choices": [{"delta": {"content": "x"}}]}))

    cfg = Config.load()
    run = lambda msg: engine.stream_turn(  # noqa: E731
        cfg, BUILTIN["ollama"], "llava", [msg], transport=httpx.MockTransport(handler), record=False
    )
    plain = run(Message("user", "hi"))
    with_image = run(Message("user", "hi", images=[_part()]))
    assert with_image.usage.estimated
    assert with_image.usage.input_tokens - plain.usage.input_tokens == 1000


def test_reported_usage_reaches_the_cost():
    def handler(request):
        return httpx.Response(
            200,
            content=sse(
                {"choices": [{"delta": {"content": "x"}}]},
                {"choices": [], "usage": {"prompt_tokens": 2000, "completion_tokens": 10}},
            ),
        )

    cfg = Config.load()
    cfg.set("pricing", {"openai:gpt-x": {"input": 1.0, "output": 2.0}})
    result = engine.stream_turn(
        cfg,
        BUILTIN["openai"],
        "gpt-x",
        [Message("user", "hi", images=[_part()])],
        transport=httpx.MockTransport(handler),
        record=False,
    )
    assert result.usage.input_tokens == 2000 and not result.usage.estimated
    assert result.cost_usd == pytest.approx(2000 * 1.0 / 1e6 + 10 * 2.0 / 1e6)


# Models without vision ----------------------------------------------------------------------


def _openrouter_cache(**extra):
    path = cache_dir() / "openrouter_prices.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"fetched_at": time.time(), "prices": {}, "context": {}, **extra}))


def test_parse_openrouter_text_only():
    data = {
        "data": [
            {"id": "a/text", "architecture": {"input_modalities": ["text"]}},
            {"id": "a/vision", "architecture": {"input_modalities": ["text", "image"]}},
            {"id": "a/unknown"},
            {"id": "a/empty", "architecture": {"input_modalities": []}},
            "junk",
        ]
    }
    assert catalog._parse_openrouter_text_only(data) == ["a/text"]
    assert catalog._parse_openrouter_text_only(None) == []


def test_known_text_only_model_fails_before_any_request():
    _openrouter_cache(text_only=["deepseek/deepseek-chat"])
    cfg = Config.load()

    def handler(request):
        raise AssertionError("no request should be made")

    with pytest.raises(ProviderError) as info:
        engine.stream_turn(
            cfg,
            BUILTIN["deepseek"],
            "deepseek-chat",
            [Message("user", "hi", images=[_part()])],
            transport=httpx.MockTransport(handler),
            record=False,
        )
    assert "cannot read images" in info.value.message
    assert "/model" in info.value.hint


def test_text_only_model_is_fine_without_images():
    _openrouter_cache(text_only=["deepseek/deepseek-chat"])
    cfg = Config.load()
    result = engine.stream_turn(
        cfg,
        BUILTIN["deepseek"],
        "deepseek-chat",
        [Message("user", "hi")],
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, content=sse({"choices": [{"delta": {"content": "ok"}}]}))
        ),
        record=False,
    )
    assert result.text == "ok"


def test_supports_images_unknown_without_cache_or_prefix():
    cat = catalog.Catalog(Config.load())
    assert cat.supports_images("deepseek", "deepseek-chat", "deepseek") is None
    assert cat.supports_images("ollama", "llama3", None) is None


def test_provider_400_with_images_becomes_a_friendly_error_that_keeps_the_detail():
    def handler(request):
        return httpx.Response(400, json={"error": {"message": "unknown variant `image_url`"}})

    cfg = Config.load()
    with pytest.raises(ProviderError) as info:
        engine.stream_turn(
            cfg,
            BUILTIN["ollama"],
            "llama3",
            [Message("user", "hi", images=[_part()])],
            transport=httpx.MockTransport(handler),
            record=False,
        )
    assert "may not support vision" in info.value.message
    assert "unknown variant" in info.value.message
    assert info.value.status == 400


def test_provider_400_without_images_is_left_alone():
    def handler(request):
        return httpx.Response(400, json={"error": {"message": "bad thing"}})

    with pytest.raises(ProviderError) as info:
        engine.stream_turn(
            Config.load(),
            BUILTIN["ollama"],
            "llama3",
            [Message("user", "hi")],
            transport=httpx.MockTransport(handler),
            record=False,
        )
    assert "vision" not in info.value.message


# Chat and history ---------------------------------------------------------------------------


def _chat(monkeypatch, resume=None):
    cfg = Config.load()
    cfg.set("default_model", "ollama:llava")
    sent = []

    def fake(cfg_, spec, model, messages, *a, **kw):
        sent.append([(m.content, [i.name for i in m.sent_images()]) for m in messages])
        return TurnResult(spec, model, "a cat", Usage(10, 2), 0.0, 0.1)

    monkeypatch.setattr("kunji.chat.stream_turn", fake)
    return ChatSession(cfg, resume=resume), sent


def test_file_command_attaches_image_and_send_saves_only_a_reference(
    tmp_path, console_at, monkeypatch
):
    console = console_at(100)
    session, sent = _chat(monkeypatch)
    session.command(f'/file "{_file(tmp_path, "shot.png", PNG)}"')
    out = console.export_text(styles=False, clear=False)
    assert "Attached" in out and "PNG image" in out
    assert "(1 image)" in session.toolbar_text(width=120)
    session.send("what is this?")
    assert sent == [[("what is this?", ["shot.png"])]]
    assert session.pending == []
    raw = (history.chats_dir() / f"{session.record.id}.json").read_text(encoding="utf-8")
    saved = json.loads(raw)["messages"][0]
    assert saved["content"] == "what is this?"
    assert saved["images"] == [
        {
            "name": "shot.png",
            "media_type": "image/png",
            "size": len(PNG),
            "sha256": hashlib.sha256(PNG).hexdigest(),
        }
    ]
    assert base64.b64encode(PNG).decode() not in raw and "iVBOR" not in raw


def test_resume_with_image_reference_works_and_explains(tmp_path, console_at, monkeypatch):
    console = console_at(120)
    session, _ = _chat(monkeypatch)
    session.command(f'/file "{_file(tmp_path, "shot.png", PNG)}"')
    session.send("what is this?")
    record = history.find(session.record.id)

    resumed, sent = _chat(monkeypatch, resume=record)
    resumed.header()
    out = console.export_text(styles=False, clear=False)
    assert "1 image in this chat won't be sent again" in out
    resumed.send("and its colour?")
    first = sent[0][0]
    assert first == ("what is this?", [])  # nothing re-sent...
    assert resumed.messages[0].images[0].name == "shot.png"  # ...but the reference is kept
    assert resumed.messages[0].wire_text().endswith("[Image attachment not re-sent: shot.png]")
    # saved again with the reference intact
    again = json.loads((history.chats_dir() / f"{record.id}.json").read_text(encoding="utf-8"))
    assert again["messages"][0]["images"][0]["sha256"] == hashlib.sha256(PNG).hexdigest()


def test_image_only_message_survives_resume(monkeypatch):
    record = history.ChatRecord(
        id="abc123",
        model="ollama:llava",
        messages=[
            {"role": "user", "content": "", "images": [_part().to_ref()]},
            {"role": "assistant", "content": "a cat"},
        ],
    )
    session, _ = _chat(monkeypatch, resume=record)
    assert len(session.messages) == 2 and session.messages[0].images[0].name == "shot.png"


def test_old_history_without_images_still_loads(monkeypatch):
    record = history.ChatRecord(
        id="old111",
        model="ollama:llava",
        messages=[{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}],
    )
    session, _ = _chat(monkeypatch, resume=record)
    assert [(m.content, m.images) for m in session.messages] == [("hi", []), ("yo", [])]


@pytest.mark.parametrize("bad", ["x", 5, [None, 3, {}], [{"name": "a", "media_type": "text/x"}]])
def test_malformed_saved_image_references_are_ignored(monkeypatch, bad):
    record = history.ChatRecord(
        id="bad111",
        model="ollama:llava",
        messages=[{"role": "user", "content": "hi", "images": bad}],
    )
    session, _ = _chat(monkeypatch, resume=record)
    assert session.messages[0].images == []


def test_failed_send_keeps_the_image_attached(tmp_path, console_at, monkeypatch):
    console_at(100)
    session, _ = _chat(monkeypatch)
    session.command(f'/file "{_file(tmp_path, "shot.png", PNG)}"')

    def boom(*a, **kw):
        raise ProviderError("llava cannot read images.")

    monkeypatch.setattr("kunji.chat.stream_turn", boom)
    session.send("what is this?")
    assert session.messages == [] and len(session.pending) == 1


def test_file_warns_when_current_model_is_known_text_only(tmp_path, console_at, monkeypatch):
    console = console_at(120)
    _openrouter_cache(text_only=["deepseek/deepseek-chat"])
    cfg = Config.load()
    cfg.set("default_model", "deepseek:deepseek-chat")
    session = ChatSession(cfg)
    session.command(f'/file "{_file(tmp_path, "shot.png", PNG)}"')
    assert "cannot read images" in console.export_text(styles=False, clear=False)


def test_history_markdown_notes_images_without_data():
    record = history.ChatRecord(
        id="m1",
        model="x:y",
        messages=[{"role": "user", "content": "hi", "images": [_part().to_ref()]}],
    )
    md = history.to_markdown(record)
    assert "[image: shot.png, 0 KB]" in md


def test_system_file_rejects_image(tmp_path):
    from kunji.cli import resolve_system

    with pytest.raises(AttachmentError, match="image"):
        resolve_system(None, _file(tmp_path, "s.png", PNG))


def test_text_starting_with_bm_is_not_called_a_bmp(tmp_path):
    item = attachments.load(_file(tmp_path, "c.py", b"BMAX = 10\nprint(BMAX)\n"))
    assert item.text.startswith("BMAX") and item.image is None
    padded = b"BM" + b"\0" * 40  # right start, wrong header fields
    with pytest.raises(AttachmentError, match="binary"):
        attachments.load(_file(tmp_path, "d.bin", padded))


def test_image_only_saved_prompt_renders_and_runs(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from kunji import prompts
    from kunji.cli import app

    p = prompts.Prompt("review", "check it", "Review: {input}")
    with pytest.raises(prompts.PromptError):
        prompts.render(p, "")
    assert prompts.render(p, "", has_images=True) == "Review:"
    monkeypatch.setattr(prompts, "get", lambda name: p)
    seen = {}
    monkeypatch.setattr(
        "kunji.cli.one_shot",
        lambda cfg, content, model, system, raw, images=None: seen.update(c=content, i=images),
    )
    result = CliRunner().invoke(app, ["run-prompt", "review", "-f", _file(tmp_path, "s.png", PNG)])
    assert result.exit_code == 0, result.output
    assert seen["c"] == "Review:" and len(seen["i"]) == 1


def test_edit_keeps_saved_image_references(monkeypatch):
    session, sent = _chat(monkeypatch)
    ref = ImagePart("shot.png", "image/png", len(PNG), hashlib.sha256(PNG).hexdigest(), None)
    session.messages = [Message("user", "old", images=[ref]), Message("assistant", "a cat")]
    monkeypatch.setattr("kunji.chat.editor.edit_text", lambda base, original=None: "new")
    session.cmd_edit("")
    assert session.messages[0].content == "new"
    assert [i.name for i in session.messages[0].images] == ["shot.png"]
    assert session.messages[0].wire_text().endswith("[Image attachment not re-sent: shot.png]")


def test_edit_cannot_exceed_image_limits_with_pending_attachments(
    tmp_path, console_at, monkeypatch
):
    console_at(100)
    session, sent = _chat(monkeypatch)
    pics = [_part(name=f"{n}.png") for n in range(attachments.MAX_IMAGES)]
    session.messages = [Message("user", "old", images=pics), Message("assistant", "ok")]
    session.command(f'/file "{_file(tmp_path, "extra.png", PNG)}"')
    monkeypatch.setattr("kunji.chat.editor.edit_text", lambda base, original=None: "new")
    session.cmd_edit("")
    assert sent == []
    assert session.messages[0].content == "old" and len(session.messages) == 2
    assert len(session.pending) == 1

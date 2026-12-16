"""chat.encrypt: saved chats encrypted at rest with a key from the keychain or KUNJI_CHAT_KEY."""

import base64
import json
import os
import threading
import time
from dataclasses import asdict
from pathlib import Path

import keyring
import pytest
from keyring.backends.fail import Keyring as FailKeyring
from typer.testing import CliRunner

from kunji import chatcrypto, history, history_index, keystore
from kunji.cli import app
from kunji.config import Config
from kunji.constants import KEYRING_SERVICE

runner = CliRunner()
SECRET = "the-needle-9f3c"


def set_encrypt(on: bool = True) -> None:
    cfg = Config.load()
    cfg.set("chat.encrypt", on)
    cfg.save()


def chat(text: str = SECRET, title: str = "") -> history.ChatRecord:
    record = history.new_record("ollama:llama", system="be brief")
    record.title = title
    record.messages = [
        {"role": "user", "content": text},
        {"role": "assistant", "content": "ok", "meta": {"model": "ollama:llama"}},
    ]
    history.save(record)
    return record


def files(suffix: str) -> list[Path]:
    return sorted(history.chats_dir().glob(f"*{suffix}"))


def other_key() -> str:
    return chatcrypto.encode_key(chatcrypto.new_key())


@pytest.fixture
def encrypted(isolated):
    """Encryption on, with a key made in the (fake) keychain."""
    keystore.create_chat_key()
    set_encrypt(True)
    return isolated


# Crypto helper ----------------------------------------------------------------


def test_roundtrip_and_fresh_nonce():
    key = chatcrypto.new_key()
    data = {"id": "abc123", "updated": 12.5, "title": "t", "messages": [{"content": "é"}]}
    first, second = chatcrypto.encrypt(data, key), chatcrypto.encrypt(data, key)
    assert first != second  # new nonce each time
    assert chatcrypto.decrypt(json.loads(first), key) == data
    env = json.loads(first)
    assert set(env) == {"kunji_chat", "alg", "id", "updated", "nonce", "ct"}
    assert env["alg"] == "aes-256-gcm" and len(base64.b64decode(env["nonce"])) == 12


def test_wrong_key_and_tampered_header_fail():
    key = chatcrypto.new_key()
    env = json.loads(chatcrypto.encrypt({"id": "abc123", "updated": 1.0, "title": "x"}, key))
    with pytest.raises(chatcrypto.ChatCryptoError):
        chatcrypto.decrypt(env, chatcrypto.new_key())
    for field, value in (("updated", 2.0), ("id", "zzzzzz")):
        with pytest.raises(chatcrypto.ChatCryptoError):
            chatcrypto.decrypt({**env, field: value}, key)
    with pytest.raises(chatcrypto.ChatCryptoError):
        chatcrypto.decrypt(env, key, expect_id="other1")


# Default off ------------------------------------------------------------------


def test_default_is_off_and_writes_plain_json():
    assert Config.load().get("chat.encrypt") is False
    record = chat()
    assert [p.name for p in files(".json")] == [f"{record.id}.json"]
    assert files(".kenc") == []
    assert SECRET in files(".json")[0].read_text(encoding="utf-8")
    assert keystore.chat_key_source() == "none"  # no key made unless asked for


# Saving and reading -----------------------------------------------------------


def test_encrypted_save_is_unreadable_on_disk_but_readable_by_kunji(encrypted):
    record = chat()
    assert files(".json") == []
    raw = files(".kenc")[0].read_bytes()
    assert SECRET.encode() not in raw and b"ollama" not in raw and b"be brief" not in raw
    env = json.loads(raw)
    assert env["id"] == record.id and "title" not in env and "messages" not in env
    got = history.find(record.id)
    assert got.messages[0]["content"] == SECRET and got.system == "be brief"
    assert got.title == record.title and got.created == record.created
    assert [r.id for r in history.list_all()] == [record.id]


def test_missing_key_keeps_files_and_counts_them(encrypted):
    first, second = chat(), chat("other")
    keyring.get_keyring().store.clear()
    before = {p.name: p.read_bytes() for p in files(".kenc")}
    assert history.list_all() == []
    assert history.locked_count() == 2
    assert history.locked_note(2) == "2 chats are encrypted and the key is missing or wrong."
    with pytest.raises(history.HistoryError) as exc:
        history.find(first.id)
    assert "2 chats are encrypted and the key is missing or wrong" in str(exc.value)
    assert {p.name: p.read_bytes() for p in files(".kenc")} == before
    assert second.id


def test_wrong_key_is_counted_and_files_untouched(encrypted, monkeypatch):
    chat()
    before = files(".kenc")[0].read_bytes()
    monkeypatch.setenv("KUNJI_CHAT_KEY", other_key())
    assert history.list_all() == []
    assert history.locked_count() == 1
    assert files(".kenc")[0].read_bytes() == before


@pytest.mark.parametrize("damage", ["truncate", "garbage", "empty", "flip"])
def test_corrupted_file_is_locked_not_deleted(encrypted, damage):
    chat()
    path = files(".kenc")[0]
    raw = path.read_bytes()
    bad = {
        "truncate": raw[: len(raw) // 2],
        "garbage": b"\x00\xff not json",
        "empty": b"",
        "flip": raw.replace(b'"ct": "', b'"ct": "A', 1),
    }[damage]
    path.write_bytes(bad)
    assert history.list_all() == []
    assert history.locked_count() == 1
    assert path.read_bytes() == bad


def test_tampered_header_is_locked(encrypted):
    chat()
    path = files(".kenc")[0]
    env = json.loads(path.read_text(encoding="utf-8"))
    env["updated"] += 1000
    path.write_text(json.dumps(env), encoding="utf-8")
    assert history.list_all() == [] and history.locked_count() == 1


def test_file_renamed_to_another_id_is_locked(encrypted):
    record = chat()
    path = files(".kenc")[0]
    moved = path.with_name("ffffff.kenc")
    path.rename(moved)
    assert history.list_all() == [] and history.locked_count() == 1
    assert moved.exists() and record.id != "ffffff"


def test_mixed_folder_and_encrypt_only_affects_new_saves(isolated):
    plain = chat("plain text")
    keystore.create_chat_key()
    set_encrypt(True)
    sealed = chat("sealed text")
    assert [p.name for p in files(".json")] == [f"{plain.id}.json"]
    assert [p.name for p in files(".kenc")] == [f"{sealed.id}.kenc"]
    assert {r.id for r in history.list_all()} == {plain.id, sealed.id}
    set_encrypt(False)  # off again: the encrypted chat is still readable, and stays encrypted
    assert {r.id for r in history.list_all()} == {plain.id, sealed.id}
    again = history.find(sealed.id)
    again.messages.append({"role": "user", "content": "more"})
    history.save(again)
    assert [p.name for p in files(".kenc")] == [f"{sealed.id}.kenc"]
    assert len(history.find(sealed.id).messages) == 3


def test_resaving_a_plain_chat_with_encryption_on_replaces_the_plain_file(isolated):
    record = chat()
    keystore.create_chat_key()
    set_encrypt(True)
    history.save(history.find(record.id))
    assert files(".json") == [] and len(files(".kenc")) == 1


def test_save_without_key_refuses_instead_of_writing_plain(encrypted):
    keyring.get_keyring().store.clear()
    record = history.new_record("ollama:llama")
    record.messages = [{"role": "user", "content": SECRET}]
    with pytest.raises(history.HistoryError):
        history.save(record)
    assert [p for p in history.chats_dir().glob("*") if p.suffix in (".json", ".kenc")] == []


def test_env_key_works_without_a_keychain(isolated, monkeypatch):
    keyring.set_keyring(FailKeyring())
    assert keystore.get_chat_key() is None
    with pytest.raises(keystore.KeyStoreError):
        keystore.create_chat_key()
    key = other_key()
    monkeypatch.setenv("KUNJI_CHAT_KEY", key)
    assert keystore.chat_key_source() == "env"
    set_encrypt(True)
    record = chat()
    assert history.find(record.id).messages[0]["content"] == SECRET
    assert keystore.export_chat_key() == key


def test_bad_env_key_is_an_error(monkeypatch):
    monkeypatch.setenv("KUNJI_CHAT_KEY", "not-a-key")
    with pytest.raises(keystore.KeyStoreError):
        keystore.get_chat_key()
    monkeypatch.setenv("KUNJI_CHAT_KEY", base64.b64encode(b"short").decode())
    with pytest.raises(keystore.KeyStoreError):
        keystore.get_chat_key()


def test_concurrent_first_key_creation_gives_one_key(isolated):
    seen: list[bytes] = []

    def make():
        seen.append(keystore.create_chat_key())

    threads = [threading.Thread(target=make) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(seen) == 8 and len(set(seen)) == 1
    assert keystore.get_chat_key() == seen[0]
    assert keyring.get_password(KEYRING_SERVICE, "_chat_key")


def test_creation_race_between_processes_settles_on_the_stored_key(isolated, monkeypatch):
    """Another process stores its key between our write and read-back: we use what is stored."""
    other = other_key()

    def other_process_writes(_seconds):
        keyring.set_password(KEYRING_SERVICE, "_chat_key", other)

    monkeypatch.setattr(keystore.time, "sleep", other_process_writes)
    assert chatcrypto.encode_key(keystore.create_chat_key()) == other
    assert chatcrypto.encode_key(keystore.get_chat_key()) == other


def test_import_refuses_to_replace_a_different_key(encrypted):
    before = keystore.export_chat_key()
    with pytest.raises(keystore.KeyStoreError, match="different chat key"):
        keystore.import_chat_key(other_key())
    assert keystore.export_chat_key() == before
    result = runner.invoke(app, ["history", "key", "import", other_key()])
    assert result.exit_code == 1
    assert keystore.export_chat_key() == before


def test_import_same_key_or_forced_replace_works(encrypted):
    keystore.import_chat_key(keystore.export_chat_key())
    new = other_key()
    result = runner.invoke(app, ["history", "key", "import", new, "--force"])
    assert result.exit_code == 0, result.output
    assert keystore.export_chat_key() == new


def test_reindex_refused_while_encryption_is_on(encrypted):
    chat()
    with pytest.raises(history.HistoryError, match="not used"):
        history.reindex()
    assert not history_index.exists()


def test_prune_reads_the_keychain_once(encrypted, monkeypatch):
    for _ in range(3):
        chat()
    for path in files(".kenc"):
        age(path, 40)
    stale = history.older_than(86400)
    calls = []
    real = keystore.get_chat_key
    monkeypatch.setattr(keystore, "get_chat_key", lambda: calls.append(1) or real())
    history.prune(stale)
    assert len(calls) <= 1


def test_key_is_not_stored_next_to_chats(encrypted):
    chat()
    key = keystore.export_chat_key()
    for path in Path(os.environ["KUNJI_HOME"]).rglob("*"):
        if path.is_file():
            assert key not in path.read_text(encoding="utf-8", errors="ignore"), path


# Search, prune, delete --------------------------------------------------------


def test_search_works_on_encrypted_chats(encrypted):
    record = chat()
    hits = history.search(SECRET)
    assert [h.record.id for h in hits] == [record.id]
    result = runner.invoke(app, ["history", "search", SECRET])
    assert result.exit_code == 0 and record.id in result.output


@pytest.mark.skipif(not history_index.available(), reason="SQLite has no FTS5 trigram")
def test_index_is_dropped_when_encryption_is_enabled_and_not_used(isolated):
    chat("some plain words here")
    assert history.search("plain words")
    assert history_index.exists()
    keystore.create_chat_key()
    result = runner.invoke(app, ["config", "set", "chat.encrypt", "true"])
    assert result.exit_code == 0, result.output
    assert not history_index.exists()
    chat(SECRET)
    assert [h.record.title for h in history.search("plain words")]  # plain chat still found
    assert history.search(SECRET)
    assert not history_index.exists()  # never rebuilt while encryption is on


@pytest.mark.skipif(not history_index.available(), reason="SQLite has no FTS5 trigram")
def test_index_not_used_when_encrypted_chats_exist_even_if_setting_is_off(encrypted):
    record = chat()
    set_encrypt(False)
    assert [h.record.id for h in history.search(SECRET)] == [record.id]
    assert not history_index.exists()


def age(path: Path, days: float) -> None:
    """Rewrite an encrypted chat so its last activity was `days` ago."""
    env = json.loads(path.read_text(encoding="utf-8"))
    record = chatcrypto.decrypt(env, keystore.get_chat_key() or b"")
    record["updated"] = time.time() - days * 86400
    path.write_bytes(chatcrypto.encrypt(record, keystore.get_chat_key() or b""))


def test_prune_deletes_old_encrypted_chats_only(encrypted):
    old, new = chat("old"), chat("new")
    age(history.chats_dir() / f"{old.id}.kenc", 40)
    stale = history.older_than(30 * 86400)
    assert [s.record.id for s in stale] == [old.id]
    result = history.prune(stale)
    assert result.deleted == 1 and not result.failed
    assert [p.name for p in files(".kenc")] == [f"{new.id}.kenc"]


def test_prune_never_touches_chats_it_cannot_open(encrypted, monkeypatch):
    old = chat("old")
    age(history.chats_dir() / f"{old.id}.kenc", 400)
    monkeypatch.setenv("KUNJI_CHAT_KEY", other_key())
    assert history.older_than(30 * 86400) == []
    assert history.auto_prune(30) == 0
    assert len(files(".kenc")) == 1


def test_delete_removes_encrypted_chat(encrypted):
    record = chat()
    history.delete(record.id)
    assert files(".kenc") == []


# encrypt / decrypt commands ---------------------------------------------------


def test_encrypt_then_decrypt_roundtrip_is_lossless_and_idempotent(isolated):
    a, b = chat("alpha"), chat("beta")
    before = {r.id: r for r in history.list_all()}
    keystore.create_chat_key()
    result = runner.invoke(app, ["history", "encrypt"])
    assert result.exit_code == 0, result.output
    assert "Encrypted 2 chats" in result.output
    assert files(".json") == [] and len(files(".kenc")) == 2
    assert {r.id: r for r in history.list_all()} == before
    again = runner.invoke(app, ["history", "encrypt"])
    assert "Encrypted 0 chats" in again.output and "2 already encrypted" in again.output
    back = runner.invoke(app, ["history", "decrypt"])
    assert back.exit_code == 0 and "Decrypted 2 chats" in back.output
    assert files(".kenc") == [] and len(files(".json")) == 2
    assert {r.id: r for r in history.list_all()} == before
    assert a.id and b.id


def test_encrypt_creates_the_key_when_missing(isolated):
    chat()
    assert keystore.get_chat_key() is None
    assert runner.invoke(app, ["history", "encrypt"]).exit_code == 0
    assert keystore.get_chat_key() is not None


def test_convert_counts_a_finished_chat_once_whatever_the_directory_order(isolated, monkeypatch):
    for text in ("a", "b"):
        chat(text)
    history.convert(True)
    # An interrupted run: one chat has both its encrypted copy and its plain original.
    record = history.list_all()[0]
    (history.chats_dir() / f"{record.id}.json").write_text(
        json.dumps(asdict(record)), encoding="utf-8"
    )
    real = history.chat_files
    # The plain original is visited before its encrypted copy (iterdir order is arbitrary).
    monkeypatch.setattr(
        history,
        "chat_files",
        lambda *a, **k: sorted(real(*a, **k), key=lambda p: p.suffix != ".json"),
    )
    result = history.convert(True)
    assert result.converted == 1 and result.skipped == 1 and not result.failed
    assert files(".json") == [] and len(files(".kenc")) == 2


def test_encrypt_interrupted_then_rerun_finishes(isolated, monkeypatch):
    for text in ("a", "b", "c"):
        chat(text)
    before = {r.id: r for r in history.list_all()}
    real_unlink = Path.unlink
    calls = {"n": 0}

    def flaky(self, *args, **kwargs):
        if self.suffix == ".json" and not self.name.startswith("."):
            calls["n"] += 1
            if calls["n"] == 2:
                raise KeyboardInterrupt
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", flaky)
    with pytest.raises(KeyboardInterrupt):
        history.convert(True)
    monkeypatch.setattr(Path, "unlink", real_unlink)
    # Interrupted between writing the copy and removing the original: nothing lost, no duplicates.
    assert {r.id: r for r in history.list_all()} == before
    result = history.convert(True)
    assert result.converted + result.skipped == 3 and not result.failed
    assert files(".json") == [] and len(files(".kenc")) == 3
    assert {r.id: r for r in history.list_all()} == before


def test_a_failing_file_is_reported_and_left_alone(isolated):
    good = chat("good")
    bad = history.chats_dir() / "badbad.json"
    bad.write_text("{not json", encoding="utf-8")
    result = runner.invoke(app, ["history", "encrypt"])
    assert result.exit_code == 1
    assert "Encrypted 1 chat" in result.output and "badbad.json" in result.output
    assert bad.read_text(encoding="utf-8") == "{not json"
    assert [p.name for p in files(".kenc")] == [f"{good.id}.kenc"]


def test_existing_unopenable_copy_is_never_overwritten(isolated, monkeypatch):
    record = chat()
    keystore.create_chat_key()
    foreign = history.chats_dir() / f"{record.id}.kenc"
    foreign.write_bytes(
        chatcrypto.encrypt({"id": record.id, "updated": 1.0, "title": "x"}, chatcrypto.new_key())
    )
    before = foreign.read_bytes()
    result = history.convert(True)
    assert result.converted == 0 and len(result.failed) == 1
    assert foreign.read_bytes() == before
    assert (history.chats_dir() / f"{record.id}.json").exists()


def test_decrypt_without_key_refuses(encrypted):
    chat()
    keyring.get_keyring().store.clear()
    result = runner.invoke(app, ["history", "decrypt"])
    assert result.exit_code == 1 and "no chat key" in result.output.lower()
    assert len(files(".kenc")) == 1


# History commands report locked chats -----------------------------------------


def test_history_list_reports_locked_chats(encrypted):
    chat()
    keyring.get_keyring().store.clear()
    result = runner.invoke(app, ["history"])
    assert result.exit_code == 0
    assert "1 chat is encrypted and the key is missing or wrong" in result.output
    assert "history key import" in result.output


def test_history_list_and_show_work_with_the_key(encrypted):
    record = chat()
    listed = runner.invoke(app, ["history"])
    assert record.id in listed.output and "encrypted" not in listed.output
    shown = runner.invoke(app, ["history", "show", record.id])
    assert shown.exit_code == 0 and SECRET in shown.output


def test_export_notes_that_the_file_is_plain(encrypted, tmp_path):
    record = chat()
    out = tmp_path / "out.md"
    result = runner.invoke(app, ["history", "export", record.id, "-o", str(out)])
    assert result.exit_code == 0 and "not encrypted" in result.output
    assert SECRET in out.read_text(encoding="utf-8")


# config set chat.encrypt ------------------------------------------------------


def test_config_set_creates_key_and_turns_on(isolated):
    result = runner.invoke(app, ["config", "set", "chat.encrypt", "true"])
    assert result.exit_code == 0, result.output
    assert Config.load().get("chat.encrypt") is True
    assert keystore.get_chat_key() is not None


def test_config_set_refuses_without_keychain_or_env_key(isolated):
    keyring.set_keyring(FailKeyring())
    result = runner.invoke(app, ["config", "set", "chat.encrypt", "true"])
    assert result.exit_code == 1
    assert "KUNJI_CHAT_KEY" in result.output
    assert Config.load().get("chat.encrypt") is False


def test_config_set_accepts_env_key_without_keychain(isolated, monkeypatch):
    keyring.set_keyring(FailKeyring())
    monkeypatch.setenv("KUNJI_CHAT_KEY", other_key())
    assert runner.invoke(app, ["config", "set", "chat.encrypt", "true"]).exit_code == 0
    assert Config.load().get("chat.encrypt") is True


def test_config_set_rejects_non_boolean(isolated):
    result = runner.invoke(app, ["config", "set", "chat.encrypt", "maybe"])
    assert result.exit_code == 2


# key export / import / delete -------------------------------------------------


def test_key_export_import_roundtrip_restores_access(encrypted):
    record = chat()
    exported = runner.invoke(app, ["history", "key", "export"])
    assert exported.exit_code == 0
    key = exported.stdout.strip()
    assert chatcrypto.decode_key(key)
    keyring.get_keyring().store.clear()
    assert history.list_all() == []
    imported = runner.invoke(app, ["history", "key", "import"], input=key + "\n")
    assert imported.exit_code == 0, imported.output
    assert key not in imported.output
    assert [r.id for r in history.list_all()] == [record.id]


def test_key_export_warns_and_needs_a_key(isolated):
    result = runner.invoke(app, ["history", "key", "export"])
    assert result.exit_code == 1
    encrypted_key = keystore.create_chat_key()
    result = runner.invoke(app, ["history", "key", "export"])
    assert "Anyone with this key" in result.output
    assert chatcrypto.encode_key(encrypted_key) in result.stdout


def test_key_import_rejects_garbage(isolated):
    result = runner.invoke(app, ["history", "key", "import", "nope"])
    assert result.exit_code == 1 and keystore.get_chat_key() is None


def test_key_delete_warns_and_chats_stay_locked(encrypted):
    chat()
    result = runner.invoke(app, ["history", "key", "delete", "--yes"])
    assert result.exit_code == 0
    assert "can't be opened" in result.output
    assert keystore.get_chat_key() is None
    assert len(files(".kenc")) == 1 and history.locked_count() == 1


def test_key_delete_asks_first(encrypted):
    result = runner.invoke(app, ["history", "key", "delete"], input="n\n")
    assert result.exit_code != 0
    assert keystore.get_chat_key() is not None


def test_turning_encryption_off_keeps_the_key(encrypted):
    chat()
    runner.invoke(app, ["config", "set", "chat.encrypt", "false"])
    assert keystore.get_chat_key() is not None


# Review findings --------------------------------------------------------------


def test_import_guard_applies_even_when_env_key_is_set(encrypted, monkeypatch):
    before = keystore.export_chat_key()
    monkeypatch.setenv(keystore.CHAT_KEY_ENV, "")
    with pytest.raises(keystore.KeyStoreError, match="different chat key"):
        keystore.import_chat_key(other_key())
    monkeypatch.setenv(keystore.CHAT_KEY_ENV, other_key())
    with pytest.raises(keystore.KeyStoreError, match="different chat key"):
        keystore.import_chat_key(other_key())
    monkeypatch.delenv(keystore.CHAT_KEY_ENV)
    assert keystore.export_chat_key() == before


def test_encrypt_refuses_when_the_index_cannot_be_removed(isolated, monkeypatch):
    record = chat()
    monkeypatch.setattr(history_index, "drop", lambda: False)
    result = runner.invoke(app, ["history", "encrypt"])
    assert result.exit_code == 1
    assert "index" in result.output
    assert (history.chats_dir() / f"{record.id}.json").exists()
    assert files(".kenc") == []


def test_enabling_encryption_warns_when_the_index_cannot_be_removed(isolated, monkeypatch):
    monkeypatch.setattr(history_index, "drop", lambda: False)
    result = runner.invoke(app, ["config", "set", "chat.encrypt", "true"])
    assert result.exit_code == 0, result.output
    assert "search index could not be cleaned" in result.output.replace("\n", " ")


def test_save_fails_closed_when_settings_become_unreadable(encrypted):
    record = history.new_record("ollama:llama")
    record.messages = [{"role": "user", "content": SECRET}]
    Config.load().path.write_text("this is = [not toml", encoding="utf-8")
    with pytest.raises(history.HistoryError, match="settings"):
        history.save(record)
    assert files(".json") == [] and files(".kenc") == []


def test_conversion_does_not_lose_a_save_made_while_it_runs(isolated, monkeypatch):
    record = chat("first")
    real_encrypt = chatcrypto.encrypt
    saved = threading.Event()

    def newer_save() -> None:
        record.messages.append({"role": "user", "content": "newer-message"})
        history.save(record)
        saved.set()

    def encrypt_while_chat_saves(data, key):
        thread = threading.Thread(target=newer_save, daemon=True)
        thread.start()
        time.sleep(0.3)  # the chat's save arrives mid-conversion
        return real_encrypt(data, key)

    monkeypatch.setattr(chatcrypto, "encrypt", encrypt_while_chat_saves)
    result = history.convert(True)
    assert result.converted == 1 and not result.failed
    assert saved.wait(5)
    monkeypatch.setattr(chatcrypto, "encrypt", real_encrypt)
    (loaded,) = history.list_all()
    assert "newer-message" in [m["content"] for m in loaded.messages]


def test_save_waiting_on_conversion_writes_encrypted_not_plain(isolated, monkeypatch):
    record = chat("first")
    real_encrypt = chatcrypto.encrypt
    saver: list[threading.Thread] = []

    def save_while_converting() -> None:
        record.messages.append({"role": "user", "content": "newer-message"})
        history.save(record)

    def slow_encrypt(data, key):
        # Only the conversion starts the competing save; the save's own encrypt call must not
        # start another one, or saves keep chaining and one is still mid-write at the check.
        if not saver:
            saver.append(threading.Thread(target=save_while_converting, daemon=True))
            saver[0].start()
            time.sleep(0.3)
        return real_encrypt(data, key)

    monkeypatch.setattr(chatcrypto, "encrypt", slow_encrypt)
    assert history.convert(True).converted == 1
    saver[0].join(timeout=10)  # wait for the save itself, not a fixed time (slow CI runners)
    assert not saver[0].is_alive()
    monkeypatch.setattr(chatcrypto, "encrypt", real_encrypt)
    assert files(".json") == [] and len(files(".kenc")) == 1
    (loaded,) = history.list_all()
    assert "newer-message" in [m["content"] for m in loaded.messages]


@pytest.mark.parametrize("to_encrypted", [True, False])
def test_resumed_conversion_keeps_a_newer_destination(isolated, to_encrypted):
    keystore.create_chat_key()
    record = chat("old")
    if not to_encrypted:
        history.convert(True)
        (loaded,) = history.list_all()
        record = loaded
    # Source is the older copy; write a newer copy in the destination format by hand.
    key = keystore.get_chat_key()
    source = history.chats_dir() / f"{record.id}{'.json' if to_encrypted else '.kenc'}"
    dest = history.chats_dir() / f"{record.id}{'.kenc' if to_encrypted else '.json'}"
    newer = history.asdict(record) | {"updated": record.updated + 100}
    newer["messages"] = [*newer["messages"], {"role": "user", "content": "newer-message"}]
    if to_encrypted:
        dest.write_bytes(chatcrypto.encrypt(newer, key))
    else:
        dest.write_text(json.dumps(newer), encoding="utf-8")
    assert source.exists()
    result = history.convert(to_encrypted)
    assert not result.failed and not source.exists()
    (loaded,) = history.list_all()
    assert "newer-message" in [m["content"] for m in loaded.messages]


def test_prune_keeps_a_chat_whose_other_copy_is_recent(encrypted):
    record = chat()
    keep = history.chats_dir() / f"{record.id}.json"
    old = history.asdict(record) | {"updated": time.time() - 90 * 86400}
    sealed = history.chats_dir() / f"{record.id}.kenc"
    sealed.write_bytes(chatcrypto.encrypt(old, keystore.get_chat_key()))
    keep.write_text(json.dumps(history.asdict(record) | {"updated": time.time()}))
    result = history.prune(history.older_than(30 * 86400))
    assert result.deleted == 0
    assert keep.exists() and sealed.exists()


def test_keychain_read_failure_is_an_error_not_absence(isolated, monkeypatch):
    keystore.create_chat_key()
    before = keyring.get_password(KEYRING_SERVICE, "_chat_key")

    def broken(*_a):
        raise keyring.errors.KeyringError("locked")

    monkeypatch.setattr(keyring, "get_password", broken)
    with pytest.raises(keystore.KeyStoreError):
        keystore.get_chat_key()
    with pytest.raises(keystore.KeyStoreError):
        keystore.create_chat_key()
    with pytest.raises(keystore.KeyStoreError):
        keystore.import_chat_key(other_key())
    monkeypatch.undo()
    assert keyring.get_password(KEYRING_SERVICE, "_chat_key") == before


def test_key_delete_removes_keychain_key_even_with_env_override(encrypted, monkeypatch):
    monkeypatch.setenv("KUNJI_CHAT_KEY", other_key())
    result = runner.invoke(app, ["history", "key", "delete", "--yes"])
    assert result.exit_code == 0
    assert keyring.get_password(KEYRING_SERVICE, "_chat_key") is None
    assert os.environ.get("KUNJI_CHAT_KEY")


# Third review round -----------------------------------------------------------


@pytest.mark.skipif(not history_index.available(), reason="SQLite has no FTS5 trigram")
def test_search_during_conversion_cannot_leave_a_plain_index(isolated, monkeypatch):
    chat("some plain words here")
    chat("more plain words there")
    real_create = keystore.create_chat_key

    def search_then_create():  # a search lands after the index drop, before any .kenc write
        history.search("plain words")
        return real_create()

    monkeypatch.setattr(keystore, "create_chat_key", search_then_create)
    result = history.convert(True)
    assert result.converted == 2 and not result.failed
    assert not history_index.exists()


@pytest.mark.skipif(not history_index.available(), reason="SQLite has no FTS5 trigram")
def test_search_does_not_build_index_once_encrypted_chat_exists(encrypted):
    chat()
    set_encrypt(False)
    history.search("plain words")
    assert not history_index.exists()


def test_key_export_from_keychain_ignores_env_key(encrypted, monkeypatch):
    stored = keystore.export_chat_key()
    env_key = other_key()
    monkeypatch.setenv(keystore.CHAT_KEY_ENV, env_key)
    assert keystore.export_chat_key() == env_key
    assert keystore.export_chat_key(from_keychain=True) == stored
    result = runner.invoke(app, ["history", "key", "export", "--from", "keychain"])
    assert result.exit_code == 0, result.output
    assert stored in result.output and env_key not in result.output
    with pytest.raises(keystore.KeyStoreError) as info:
        keystore.import_chat_key(other_key())
    assert "--from keychain" in info.value.hint

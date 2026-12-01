"""The history search index (SQLite FTS5): same results as the plain scan, kept in sync, safe."""

import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from kunji import history, history_index
from kunji.cli import app

runner = CliRunner()
needs_fts = pytest.mark.skipif(not history_index.available(), reason="SQLite has no FTS5 trigram")


def chat(title: str, *texts: str) -> history.ChatRecord:
    record = history.new_record("ollama:llama")
    record.title = title
    record.messages = [
        {"role": "user" if i % 2 == 0 else "assistant", "content": t} for i, t in enumerate(texts)
    ]
    history.save(record)
    return record


def corpus() -> dict[str, history.ChatRecord]:
    return {
        "py": chat(
            "Python lists", "How do I sort a list in Python?", "Use sorted() or list.sort()."
        ),
        "cook": chat("Dinner", "A recipe for PASTA with garlic", "Boil water first."),
        "quote": chat("Quotes", 'He said "hello" to the *world* - NEAR AND OR NOT done'),
        "uni": chat("Café notes", "Visit the café on Rue Cler. ÉCOLE too."),
        "multi": chat("Spaces", "double  space and\nnew line"),
        "turk": chat("İstanbul trip", "Flying to İstanbul and İZMİR soon"),
        "nul": chat("Nul", "before\x00after the break"),
    }


QUERIES = [
    "python",
    "PYTHON",
    "sort",
    "pasta",
    "garlic",
    "recipe for",
    '"hello"',
    'say"',
    "*world*",
    "NEAR",
    "AND OR",
    "- NEAR",
    "done",
    "café",
    "école",
    "rue cler",
    "double  space",
    "new line",
    "lists",
    "nothing-matches-this",
    "' OR 1=1 --",
    "a;b)",
    "(",
    "col:python",
    "title:python",
    "^python",
    "İstan",
    "istanbul",
    "i̇stan",
    "izmir",
    "mir soon",
    "after",
    "before after",
    "re\x00af",
]


def ids_of(hits):
    return {h.record.id for h in hits}


@needs_fts
@pytest.mark.parametrize("query", QUERIES)
def test_same_results_as_scan(query):
    corpus()
    expected = history._search_scan(query.strip().lower(), 30)
    got = history.search(query)
    assert ids_of(got) == ids_of(expected)
    assert {h.record.id: h.snippet for h in got} == {h.record.id: h.snippet for h in expected}


@needs_fts
def test_index_is_built_on_first_search_and_marks_the_match():
    rec = chat("Python lists", "How do I sort a list in Python?")
    assert not history_index.exists()
    hits = history.search("sort")
    assert history_index.exists()
    assert [h.record.id for h in hits] == [rec.id]
    hit = hits[0]
    assert hit.match and hit.snippet[slice(*hit.match)].lower() == "sort"


@needs_fts
def test_title_matches_rank_above_message_matches():
    body = chat("Cooking", "unicorn unicorn unicorn")
    title = chat("unicorn", "hi")
    assert [h.record.id for h in history.search("unicorn")][:2] == [title.id, body.id]


@needs_fts
def test_limit():
    for i in range(5):
        chat(f"t{i}", "shared words here")
    assert len(history.search("shared", limit=3)) == 3


@needs_fts
def test_save_updates_existing_index():
    rec = chat("One", "alpha")
    assert history.search("alpha")
    assert history_index.exists()
    rec.messages.append({"role": "user", "content": "bananas arrive"})
    history.save(rec)
    with closing(history_index.connect()) as conn:  # updated by save itself, before any search
        assert conn.execute(
            "SELECT count(*) FROM chats WHERE chats MATCH '\"bananas\"'"
        ).fetchone()[0]
    assert ids_of(history.search("bananas")) == {rec.id}


@needs_fts
def test_edit_outside_kunji_is_noticed():
    rec = chat("One", "alpha")
    history.search("alpha")
    path = history.chats_dir() / f"{rec.id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["messages"][0]["content"] = "completely different gamma text"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert not history.search("alpha")
    assert ids_of(history.search("gamma")) == {rec.id}


@needs_fts
def test_file_added_and_removed_outside_kunji():
    rec = chat("One", "alpha")
    history.search("alpha")
    (history.chats_dir() / f"{rec.id}.json").unlink()
    assert history.search("alpha") == []
    other = chat("Two", "alpha again")
    assert ids_of(history.search("alpha")) == {other.id}


@needs_fts
def test_unreadable_file_is_skipped():
    chat("One", "alpha")
    (history.chats_dir() / "broken.json").write_text("{not json", encoding="utf-8")
    assert len(history.search("alpha")) == 1


@needs_fts
def test_delete_removes_from_index():
    rec = chat("One", "alpha")
    other = chat("Two", "alpha")
    history.search("alpha")
    history.delete(rec.id)
    with closing(history_index.connect()) as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM files")] == [other.id]
    assert ids_of(history.search("alpha")) == {other.id}


@needs_fts
def test_delete_all_drops_index():
    chat("One", "alpha")
    history.search("alpha")
    assert history_index.exists()
    assert history.delete_all() == 1
    assert not history_index.exists()
    assert history.search("alpha") == []


@needs_fts
def test_prune_updates_index():
    old = chat("Old", "alpha")
    keep = chat("New", "alpha")
    history.search("alpha")
    path = history.chats_dir() / f"{old.id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["updated"] = 1.0
    path.write_text(json.dumps(data), encoding="utf-8")
    result = history.prune(history.older_than(86400.0))
    assert result.deleted == 1
    with closing(history_index.connect()) as conn:
        assert [r[0] for r in conn.execute("SELECT id FROM files")] == [keep.id]


@needs_fts
def test_reindex_rebuilds_a_deleted_index():
    chat("One", "alpha")
    chat("Two", "beta")
    history.search("alpha")
    history_index.drop()
    assert history.reindex() == 2
    assert history_index.exists()
    result = runner.invoke(app, ["history", "reindex"])
    assert result.exit_code == 0
    assert "2 chats" in result.output


@needs_fts
def test_damaged_index_is_replaced():
    rec = chat("One", "alpha")
    history.search("alpha")
    history_index.index_path().write_bytes(b"this is not a database" * 100)
    assert ids_of(history.search("alpha")) == {rec.id}  # falls back to the scan
    assert ids_of(history.search("alpha")) == {rec.id}  # and the next search rebuilds
    with closing(history_index.connect()) as conn:
        assert conn.execute("SELECT count(*) FROM files").fetchone()[0] == 1


@needs_fts
def test_old_schema_version_is_rebuilt():
    rec = chat("One", "alpha")
    history.search("alpha")
    with closing(sqlite3.connect(history_index.index_path())) as conn:
        conn.execute("PRAGMA user_version = 0")
    assert ids_of(history.search("alpha")) == {rec.id}


@needs_fts
def test_busy_index_falls_back_without_deleting_it():
    rec = chat("One", "alpha")
    history.search("alpha")
    blocker = sqlite3.connect(history_index.index_path(), isolation_level=None)
    blocker.execute("BEGIN EXCLUSIVE")
    try:
        # A new chat is on disk but the index can't be written: the scan still finds both.
        other = chat("Two", "alpha")
        original = sqlite3.connect
        sqlite3.connect = lambda *a, **k: original(*a, **{**k, "timeout": 0.05})  # type: ignore
        try:
            assert ids_of(history.search("alpha")) == {rec.id, other.id}
        finally:
            sqlite3.connect = original  # type: ignore
    finally:
        blocker.rollback()
        blocker.close()
    assert history_index.exists()


@needs_fts
@pytest.mark.skipif(os.name != "posix", reason="file modes")
def test_index_file_is_private():
    chat("One", "alpha")
    history.search("alpha")
    assert history_index.index_path().stat().st_mode & 0o777 == 0o600


def test_falls_back_when_fts5_is_missing(monkeypatch):
    monkeypatch.setattr(history_index, "available", lambda: False)
    rec = chat("One", "alpha beta")
    assert ids_of(history.search("beta")) == {rec.id}
    assert not history_index.exists()
    result = runner.invoke(app, ["history", "reindex"])
    assert result.exit_code == 1
    assert "FTS5" in result.output


def test_short_search_uses_the_scan():
    rec = chat("One", "ab cd")
    assert ids_of(history.search("ab")) == {rec.id}
    assert not history_index.exists()


def test_blank_search():
    chat("One", "alpha")
    assert history.search("   ") == []


def test_match_expression_quotes_everything():
    assert history_index.match_expression('a "b" NEAR') == '"a ""b"" near"'


def test_cli_search_prints_the_match():
    chat("One", "the quick brown fox")
    result = runner.invoke(app, ["history", "search", "brown"])
    assert result.exit_code == 0
    assert "brown" in result.output


@needs_fts
def test_upsert_indexes_the_file_content_not_the_callers_copy():
    stale = chat("One", "alpha")
    history.search("alpha")
    path = history.chats_dir() / f"{stale.id}.json"
    newer = history.ChatRecord(
        **{**stale.__dict__, "messages": [{"role": "user", "content": "gamma"}]}
    )
    path.write_text(json.dumps(newer.__dict__), encoding="utf-8")
    with closing(history_index.connect()) as conn:
        history_index.upsert(conn, path, history._read)
    assert ids_of(history.search("gamma")) == {stale.id}
    assert not history.search("alpha")


SECRET = "qjxkvwzb"
SECRET_PIECES = [SECRET[i : i + 3].encode() for i in range(len(SECRET) - 2)]


def _leftovers() -> list[bytes]:
    """Pieces of the secret still in the index file, found by reading its raw bytes."""
    with closing(sqlite3.connect(history_index.index_path())) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    raw = history_index.index_path().read_bytes()
    return [piece for piece in SECRET_PIECES if piece in raw]


@needs_fts
def test_deleted_text_is_not_left_in_the_index():
    keep = chat("Keep", "ordinary words")
    gone = chat("Gone", f"the {SECRET} phrase")
    history.search("ordinary")
    assert _leftovers()
    history.delete(gone.id)
    assert not _leftovers()
    assert ids_of(history.search("ordinary")) == {keep.id}


@needs_fts
def test_text_dropped_by_a_save_is_not_left_in_the_index():
    record = chat("Undo me", "a question", f"the {SECRET} phrase")
    history.search("question")
    assert _leftovers()
    record.messages = record.messages[:1]  # what /undo or /edit does: a save with a message gone
    history.save(record)
    assert not _leftovers()
    assert ids_of(history.search("question")) == {record.id}
    assert not history.search(SECRET)


@needs_fts
def test_plain_append_does_not_rewrite_the_index(monkeypatch):
    record = chat("Grow", "a question")
    history.search("question")
    erased = []
    monkeypatch.setattr(history_index, "_erase", lambda conn: erased.append(1))
    record.messages.append({"role": "assistant", "content": "an answer"})
    history.save(record)
    assert not erased
    assert ids_of(history.search("answer")) == {record.id}
    record.messages[-1]["content"] = "changed"
    history.save(record)
    assert erased


@needs_fts
def test_pruned_text_is_not_left_in_the_index():
    old = chat("Old", f"the {SECRET} phrase")
    chat("New", "ordinary words")
    history.search("ordinary")
    path = history.chats_dir() / f"{old.id}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["updated"] = 1.0
    path.write_text(json.dumps(data), encoding="utf-8")
    assert history.prune(history.older_than(86400.0)).deleted == 1
    assert not _leftovers()


@pytest.mark.parametrize(
    ("text", "needle", "shown"),
    [
        ("İABC", "abc", "ABC"),
        ("xİİabc", "abc", "abc"),
        ("ÉCOLE", "école", "ÉCOLE"),
        ("plain Text", "text", "Text"),
    ],
)
def test_highlight_lands_on_the_matching_letters(text, needle, shown):
    span = history._find(text, needle)
    assert span and text[slice(*span)] == shown
    hit = history._match(
        history.ChatRecord(
            id="a", model="m", title="t", messages=[{"role": "user", "content": text}]
        ),
        needle,
    )
    assert hit and hit.match and hit.snippet[slice(*hit.match)] == shown


def _hold_lock():
    blocker = sqlite3.connect(history_index.index_path(), isolation_level=None)
    blocker.execute("BEGIN EXCLUSIVE")
    return blocker


def _fast_timeout(monkeypatch):
    original = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: original(*a, **{**k, "timeout": 0.05}))


def _index_bytes() -> bytes:
    base = str(history_index.index_path())
    out = b""
    for suffix in ("", "-wal"):
        try:
            with open(base + suffix, "rb") as f:
                out += f.read()
        except OSError:
            pass
    return out


WINDOWS = sys.platform == "win32"  # can't delete a file another connection has open

_INDEX_FILES = {"history-index.sqlite3" + suffix for suffix in ("", "-wal", "-shm", "-journal")}


def _marker_exists() -> bool:
    return (history_index.index_path().parent / "history-index.sqlite3.stale").exists()


def _undeletable(monkeypatch):
    """Make the index files refuse to be deleted, as an open file does on Windows."""
    original = Path.unlink

    def unlink(self, *args, **kwargs):
        if self.name in _INDEX_FILES:
            raise PermissionError(13, "in use", str(self))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)


@needs_fts
def test_delete_with_locked_index_still_erases_text(monkeypatch):
    rec = chat("Secret", "zebracorn_unique_word")
    history.search("zebracorn")
    blocker = _hold_lock()
    try:
        _fast_timeout(monkeypatch)
        dirty: list[bool] = []
        history.delete(rec.id, dirty)
        # Windows can't delete the open index, so it warns; elsewhere it is removed.
        assert bool(dirty) == WINDOWS
        assert _marker_exists() == WINDOWS
    finally:
        blocker.rollback()
        blocker.close()
    if not WINDOWS:
        assert b"zebracorn" not in _index_bytes()


@needs_fts
def test_delete_warns_when_index_cannot_be_cleaned(monkeypatch):
    rec = chat("Secret", "zebracorn_unique_word")
    history.search("zebracorn")
    blocker = _hold_lock()
    try:
        _fast_timeout(monkeypatch)
        _undeletable(monkeypatch)
        result = runner.invoke(app, ["history", "delete", rec.id])
    finally:
        blocker.rollback()
        blocker.close()
    assert result.exit_code == 0
    assert "may still hold the deleted text" in result.output


@needs_fts
def test_text_dropping_save_with_locked_index_erases_text(monkeypatch):
    rec = chat("Edit", "keep this", "zebracorn_unique_word")
    history.search("zebracorn")
    blocker = _hold_lock()
    try:
        _fast_timeout(monkeypatch)
        rec.messages = rec.messages[:1]
        history.save(rec)
        assert _marker_exists() == WINDOWS
    finally:
        blocker.rollback()
        blocker.close()
    if not WINDOWS:
        assert b"zebracorn" not in _index_bytes()
    # Either way the text is gone by the next use of the index.
    assert not history.search("zebracorn")
    assert b"zebracorn" not in _index_bytes()
    assert not _marker_exists()


@needs_fts
def test_failed_drop_leaves_a_marker_and_the_next_use_deletes_the_index(monkeypatch):
    rec = chat("Edit", "keep this", "zebracorn_unique_word")
    history.search("zebracorn")
    blocker = _hold_lock()
    with monkeypatch.context() as m:
        _fast_timeout(m)
        _undeletable(m)
        rec.messages = rec.messages[:1]
        history.save(rec)  # can't update or delete the busy index; the save still succeeds
        assert _marker_exists()
        assert not history_index.drop()
    blocker.rollback()
    blocker.close()
    assert b"zebracorn" in _index_bytes()  # still there until something deletes it
    assert ids_of(history.search("keep")) == {rec.id}  # connect() deletes it, then rebuilds
    assert b"zebracorn" not in _index_bytes()
    assert not _marker_exists()


@needs_fts
def test_index_is_not_used_while_it_cannot_be_deleted(monkeypatch):
    rec = chat("Edit", "keep this")
    history.search("keep")
    with monkeypatch.context() as m:
        _undeletable(m)
        assert not history_index.drop()
        with pytest.raises(sqlite3.Error):
            history_index.connect()
        assert ids_of(history.search("keep")) == {rec.id}  # falls back to reading the files
    assert _marker_exists()
    assert ids_of(history.search("keep")) == {rec.id}
    assert not _marker_exists()


def _hold_reader():
    """A second connection with an open read snapshot: a checkpoint can't finish past it."""
    reader = sqlite3.connect(history_index.index_path(), isolation_level=None)
    reader.execute("BEGIN")
    reader.execute("SELECT count(*) FROM files").fetchone()
    return reader


@needs_fts
def test_delete_with_a_reader_holding_the_wal_erases_text(monkeypatch):
    rec = chat("Secret", "zebracorn_unique_word")
    history.search("zebracorn")
    reader = _hold_reader()
    try:
        _fast_timeout(monkeypatch)
        dirty: list[bool] = []
        history.delete(rec.id, dirty)
        assert bool(dirty) == WINDOWS
    finally:
        reader.close()
    if not WINDOWS:
        assert b"zebracorn" not in _index_bytes()


@needs_fts
def test_delete_warns_when_checkpoint_is_busy_and_index_cannot_be_dropped(monkeypatch):
    rec = chat("Secret", "zebracorn_unique_word")
    history.search("zebracorn")
    reader = _hold_reader()
    try:
        _fast_timeout(monkeypatch)
        _undeletable(monkeypatch)
        result = runner.invoke(app, ["history", "delete", rec.id])
    finally:
        reader.close()
    assert "may still hold the deleted text" in result.output


@needs_fts
def test_search_does_not_keep_a_read_snapshot_open():
    chat("One", "zebracorn_unique_word")
    with closing(history_index.connect()) as conn:
        history_index.sync(conn, history.chats_dir(), history._read)
        history_index.candidates(conn, "zebracorn")
        assert conn.in_transaction is False
        busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
    assert busy == 0


@needs_fts
def test_delete_all_warns_when_index_cannot_be_dropped(monkeypatch):
    chat("Secret", "zebracorn_unique_word")
    history.search("zebracorn")
    _undeletable(monkeypatch)
    result = runner.invoke(app, ["history", "delete", "--all", "--yes"])
    assert result.exit_code == 0
    assert "Deleted 1 chats" in result.output
    assert "may still hold the deleted text" in result.output


@needs_fts
def test_delete_all_is_quiet_when_index_dropped():
    chat("Secret", "zebracorn_unique_word")
    history.search("zebracorn")
    result = runner.invoke(app, ["history", "delete", "--all", "--yes"])
    assert "may still hold" not in result.output


class _DeleteBeforeBegin:
    """A connection that, like another kunji, deletes the chat just before the lock is taken."""

    def __init__(self, conn, path):
        self._conn = conn
        self._path = path

    def execute(self, sql, *args):
        if sql == "BEGIN IMMEDIATE":
            self._path.unlink()
        return self._conn.execute(sql, *args)


@needs_fts
def test_upsert_does_not_bring_back_a_chat_deleted_while_waiting_for_the_lock():
    rec = chat("Gone", f"the {SECRET} phrase")
    chat("Keep", "ordinary words")
    history.search("ordinary")
    path = history.chats_dir() / f"{rec.id}.json"
    with closing(history_index.connect()) as conn:
        history_index.upsert(_DeleteBeforeBegin(conn, path), path, history._read)
    assert not _leftovers()


@needs_fts
def test_delete_cleans_an_index_left_by_a_python_with_fts5(monkeypatch):
    rec = chat("Secret", f"the {SECRET} phrase")
    history.search("secret")
    assert history_index.exists()
    monkeypatch.setattr(history_index, "available", lambda: False)
    dirty: list[bool] = []
    history.delete(rec.id, dirty)
    assert not dirty
    assert not history_index.exists()


@needs_fts
def test_delete_warns_about_a_left_over_index_that_cannot_be_deleted(monkeypatch):
    rec = chat("Secret", f"the {SECRET} phrase")
    history.search("secret")
    monkeypatch.setattr(history_index, "available", lambda: False)
    _undeletable(monkeypatch)
    dirty: list[bool] = []
    history.delete(rec.id, dirty)
    assert dirty


@needs_fts
def test_save_removes_a_left_over_index_when_fts5_is_missing(monkeypatch):
    record = chat("Undo me", "a question", f"the {SECRET} phrase")
    history.search("question")
    monkeypatch.setattr(history_index, "available", lambda: False)
    record.messages = record.messages[:1]
    history.save(record)
    assert not history_index.exists()


@needs_fts
def test_save_that_drops_text_reports_undeletable_index(monkeypatch):
    rec = chat("Secret", "question", "zebracorn_unique_word")
    history.search("zebracorn")
    blocker = _hold_lock()
    try:
        _fast_timeout(monkeypatch)
        _undeletable(monkeypatch)
        rec.messages = rec.messages[:1]
        dirty: list[bool] = []
        history.save(rec, dirty)
    finally:
        blocker.rollback()
        blocker.close()
    assert dirty


@needs_fts
def test_save_that_only_appends_is_quiet(monkeypatch):
    rec = chat("Secret", "question", "zebracorn_unique_word")
    history.search("zebracorn")
    blocker = _hold_lock()
    try:
        _fast_timeout(monkeypatch)
        _undeletable(monkeypatch)
        rec.messages.append({"role": "user", "content": "more"})
        dirty: list[bool] = []
        history.save(rec, dirty)
    finally:
        blocker.rollback()
        blocker.close()
    assert not dirty


@needs_fts
def test_chat_session_warns_after_text_dropping_save(console_at, monkeypatch):
    from kunji import checkin
    from kunji.chat import ChatSession
    from kunji.config import Config
    from kunji.providers import Message

    # ChatSession starts a PyPI update check in a background thread; keep it off the network.
    monkeypatch.setattr(checkin, "check_updates_in_background", lambda cfg: None)
    console = console_at(120)
    cfg = Config.load()
    cfg.set("default_model", "ollama:llama")
    session = ChatSession(cfg)
    session.messages = [Message("user", "question"), Message("assistant", "zebracorn_unique_word")]
    session.save()
    history.search("zebracorn")
    blocker = _hold_lock()
    try:
        _fast_timeout(monkeypatch)
        _undeletable(monkeypatch)
        session.messages.pop()
        session.save()
    finally:
        blocker.rollback()
        blocker.close()
    assert "may still hold the removed text" in console.export_text(styles=False)

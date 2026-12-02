"""A search index for saved chats (SQLite FTS5, from Python's built-in `sqlite3`).

The chat JSON files are the source of truth. This index is only a cache: delete it any time
(`kunji history reindex` rebuilds it, and so does the next search). It lives in the cache folder.

It uses FTS5's `trigram` tokenizer, so a search matches any piece of text, ignoring case, exactly
like the plain scan it replaces. Queries shorter than 3 characters can't use it.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

from kunji.config import cache_dir, ensure_dir

SCHEMA_VERSION = 1
MIN_QUERY_CHARS = 3  # the trigram tokenizer needs at least 3 characters

_SCHEMA = (
    "CREATE TABLE files (rowid INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, "
    "mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, updated REAL NOT NULL)",
    "CREATE VIRTUAL TABLE chats USING fts5(title, body, tokenize = 'trigram')",
)

_available: bool | None = None


def available() -> bool:
    """True if this Python's SQLite has FTS5 with the trigram tokenizer."""
    global _available
    if _available is None:
        try:
            with closing(sqlite3.connect(":memory:")) as conn:
                conn.execute("CREATE VIRTUAL TABLE t USING fts5(x, tokenize = 'trigram')")
            _available = True
        except sqlite3.Error:
            _available = False
    return _available


def index_path() -> Path:
    return cache_dir() / "history-index.sqlite3"


def exists() -> bool:
    return index_path().exists()


def _marker() -> Path:
    return Path(str(index_path()) + ".stale")


def drop() -> bool:
    """Delete the index (and SQLite's side files). Safe if it isn't there.

    Returns False if a file could not be removed (Windows won't delete a file another process has
    open), so the index may still hold chat text. A small marker file is then left next to it, and
    the next `connect()` deletes the index before using it.
    """
    path = index_path()
    clean = True
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            Path(str(path) + suffix).unlink(missing_ok=True)
        except OSError:
            clean = False
    try:
        if clean:
            _marker().unlink(missing_ok=True)
        else:
            ensure_dir(path.parent)
            _marker().touch()
    except OSError:
        pass
    return clean


def connect() -> sqlite3.Connection:
    """Open the index, creating it (private to this user) if needed. Raises sqlite3.Error.

    An index that an earlier `drop()` could not delete is deleted first. If it still can't be,
    this raises, and callers fall back to reading the chat files.
    """
    path = index_path()
    if _marker().exists() and not drop():
        raise sqlite3.OperationalError("the old search index could not be deleted yet")
    if not path.exists():
        ensure_dir(path.parent)
        if os.name == "posix":
            os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    try:
        # Wipe deleted chat text instead of leaving it in the file.
        conn.execute("PRAGMA secure_delete = ON")
        try:
            conn.execute("PRAGMA journal_mode = WAL")  # readers don't block the writer
        except sqlite3.Error:
            pass
        if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            conn.execute("BEGIN IMMEDIATE")
            # Re-check inside the lock: another kunji may have just built it.
            if conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                conn.execute("DROP TABLE IF EXISTS files")
                conn.execute("DROP TABLE IF EXISTS chats")
                for statement in _SCHEMA:
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.execute("COMMIT")
    except BaseException:
        conn.close()
        raise
    return conn


def fold(text: str) -> str:
    """Text as it is indexed and searched: lower case (as the plain scan does), no NULs.

    The trigram tokenizer stops reading at a NUL, so each NUL becomes a space.
    """
    return text.lower().replace("\x00", " ")


def _body(messages: list[dict]) -> str:
    return "\n".join(str(m.get("content", "")) for m in messages)


def _put(conn: sqlite3.Connection, stem: str, stat: os.stat_result, record: Any) -> bool:
    """Index one chat. True if text that was indexed before is gone from the new version.

    A save that only adds messages keeps every old term in the new row, so nothing is lost
    and nothing needs erasing. A save that drops or changes text (/edit, /undo) does.
    """
    title, body = fold(record.title), fold(_body(record.messages))
    removed = False
    row = conn.execute("SELECT rowid FROM files WHERE id = ?", (stem,)).fetchone()
    if row:
        rowid = row[0]
        old = conn.execute("SELECT title, body FROM chats WHERE rowid = ?", (rowid,)).fetchone()
        removed = old is not None and (old[0] != title or not body.startswith(old[1]))
        conn.execute("DELETE FROM chats WHERE rowid = ?", (rowid,))
        conn.execute(
            "UPDATE files SET mtime_ns = ?, size = ?, updated = ? WHERE rowid = ?",
            (stat.st_mtime_ns, stat.st_size, record.updated, rowid),
        )
    else:
        cur = conn.execute(
            "INSERT INTO files (id, mtime_ns, size, updated) VALUES (?, ?, ?, ?)",
            (stem, stat.st_mtime_ns, stat.st_size, record.updated),
        )
        rowid = cur.lastrowid
    conn.execute(
        "INSERT INTO chats (rowid, title, body) VALUES (?, ?, ?)",
        (rowid, title, body),
    )
    return removed


def _forget(conn: sqlite3.Connection, stems: list[str]) -> bool:
    """Remove chats from the index. True if anything was removed."""
    removed = False
    for stem in stems:
        row = conn.execute("SELECT rowid FROM files WHERE id = ?", (stem,)).fetchone()
        if row:
            conn.execute("DELETE FROM chats WHERE rowid = ?", (row[0],))
            conn.execute("DELETE FROM files WHERE rowid = ?", (row[0],))
            removed = True
    return removed


def _erase(conn: sqlite3.Connection) -> None:
    """Make FTS5 rewrite its segments so deleted chat text is not left in old blocks.

    `secure_delete` only wipes pages SQLite frees. FTS5 keeps deleted terms in old segments until
    they are merged, and 'optimize' merges them all (the pages it frees are then wiped).
    """
    conn.execute("INSERT INTO chats(chats) VALUES ('optimize')")


def _checkpoint(conn: sqlite3.Connection) -> None:
    """Move the WAL back into the main file and empty it, so old page images don't linger.

    The PRAGMA reports a checkpoint that could not finish (another connection holds a read
    snapshot) as a row with busy = 1, not as an exception. Raises sqlite3.OperationalError then,
    so the caller treats the index as possibly still holding the removed text.
    """
    row = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    if row is not None and row[0] != 0:
        raise sqlite3.OperationalError("the index could not be checkpointed")


def sync(conn: sqlite3.Connection, folder: Path, read: Callable[[Path], Any]) -> int:
    """Make the index match the chat files. Returns how many chats were added, changed or removed.

    A file counts as changed when its modified time or size differs from what was indexed.
    """
    on_disk: dict[str, os.stat_result] = {}
    if folder.is_dir():
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.name.endswith(".json") and not entry.name.startswith("."):
                    try:
                        on_disk[entry.name[:-5]] = entry.stat()
                    except OSError:
                        continue
    known = {
        stem: (mtime, size)
        for stem, mtime, size in conn.execute("SELECT id, mtime_ns, size FROM files")
    }
    gone = [stem for stem in known if stem not in on_disk]
    todo = [s for s, st in on_disk.items() if known.get(s) != (st.st_mtime_ns, st.st_size)]
    if not gone and not todo:
        return 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        erase = _forget(conn, gone)
        for stem in todo:
            record = read(folder / f"{stem}.json")
            if record is None:
                erase = _forget(conn, [stem]) or erase  # unreadable: same as the plain scan
            else:
                erase = _put(conn, stem, on_disk[stem], record) or erase
        if erase:
            _erase(conn)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    if erase:
        _checkpoint(conn)
    return len(gone) + len(todo)


def upsert(conn: sqlite3.Connection, path: Path, read: Callable[[Path], Any]) -> None:
    """Index what is in the file now. The stats are taken before reading, so if the file changes
    in between, the stored stats are older than the text and the next sync indexes it again.

    The file is read after the write lock is held. If another process deleted the chat and wiped
    it from the index while this one waited for the lock, the read finds nothing and the chat is
    not put back.
    """
    stat = path.stat()
    conn.execute("BEGIN IMMEDIATE")
    try:
        record = read(path)
        if record is None:
            erase = _forget(conn, [path.stem])
        else:
            erase = _put(conn, path.stem, stat, record)
        if erase:
            _erase(conn)  # a full rewrite: only when text was removed, not on a plain append
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    if erase:
        _checkpoint(conn)


def forget(conn: sqlite3.Connection, stems: list[str]) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        erase = _forget(conn, stems)
        if erase:
            _erase(conn)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    if erase:
        _checkpoint(conn)


def match_expression(needle: str) -> str:
    """The text as one quoted FTS5 phrase, so `"`, `*`, `-`, NEAR, AND... are plain characters."""
    return '"' + fold(needle).replace('"', '""') + '"'


def candidates(conn: sqlite3.Connection, needle: str) -> list[str]:
    """Chat ids that contain `needle`, best match first (titles count more), then newest.

    All rows are fetched at once so no read transaction stays open while the caller reads chat
    files. An open one would stop another kunji's checkpoint from wiping deleted text.
    """
    sql = (
        "SELECT f.id FROM chats JOIN files f ON f.rowid = chats.rowid "
        "WHERE chats MATCH ? ORDER BY bm25(chats, 5.0, 1.0), f.updated DESC"
    )
    return [stem for (stem,) in conn.execute(sql, (match_expression(needle),))]

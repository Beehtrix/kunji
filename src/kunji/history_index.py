"""A search index for saved chats (SQLite FTS5, from Python's built-in `sqlite3`).

The chat JSON files are the source of truth. This index is only a cache: delete it any time
(`kunji history reindex` rebuilds it, and so does the next search). It lives in the cache folder.

It uses FTS5's `trigram` tokenizer, so a search matches any piece of text, ignoring case, exactly
like the plain scan it replaces. Queries shorter than 3 characters can't use it.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable, Iterator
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


def drop() -> None:
    """Delete the index (and SQLite's side files). Safe if it isn't there."""
    path = index_path()
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            Path(str(path) + suffix).unlink(missing_ok=True)
        except OSError:
            pass


def connect() -> sqlite3.Connection:
    """Open the index, creating it (private to this user) if needed. Raises sqlite3.Error."""
    path = index_path()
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


def _body(messages: list[dict]) -> str:
    return "\n".join(str(m.get("content", "")) for m in messages)


def _put(conn: sqlite3.Connection, stem: str, stat: os.stat_result, record: Any) -> None:
    row = conn.execute("SELECT rowid FROM files WHERE id = ?", (stem,)).fetchone()
    if row:
        rowid = row[0]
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
        (rowid, record.title, _body(record.messages)),
    )


def _forget(conn: sqlite3.Connection, stems: list[str]) -> None:
    for stem in stems:
        row = conn.execute("SELECT rowid FROM files WHERE id = ?", (stem,)).fetchone()
        if row:
            conn.execute("DELETE FROM chats WHERE rowid = ?", (row[0],))
            conn.execute("DELETE FROM files WHERE rowid = ?", (row[0],))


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
        _forget(conn, gone)
        for stem in todo:
            record = read(folder / f"{stem}.json")
            if record is None:
                _forget(conn, [stem])  # unreadable: not searchable, same as the plain scan
            else:
                _put(conn, stem, on_disk[stem], record)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return len(gone) + len(todo)


def upsert(conn: sqlite3.Connection, path: Path, record: Any) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        _put(conn, path.stem, path.stat(), record)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def forget(conn: sqlite3.Connection, stems: list[str]) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        _forget(conn, stems)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def match_expression(needle: str) -> str:
    """The text as one quoted FTS5 phrase, so `"`, `*`, `-`, NEAR, AND... are plain characters."""
    return '"' + needle.replace('"', '""') + '"'


def candidates(conn: sqlite3.Connection, needle: str) -> Iterator[str]:
    """Chat ids that contain `needle`, best match first (titles count more), then newest."""
    sql = (
        "SELECT f.id FROM chats JOIN files f ON f.rowid = chats.rowid "
        "WHERE chats MATCH ? ORDER BY bm25(chats, 5.0, 1.0), f.updated DESC"
    )
    for (stem,) in conn.execute(sql, (match_expression(needle),)):
        yield stem

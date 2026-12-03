"""Saved conversations. Stored only on this computer, in the data folder (`chats/`).

Turn off with:  kunji config set chat.history false
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path

from kunji import history_index
from kunji.catalog import fmt_money
from kunji.config import Config, atomic_write, data_dir


class HistoryError(Exception):
    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


@dataclass
class ChatRecord:
    id: str
    model: str
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    title: str = ""
    system: str = ""
    # [{"role": "user", "content": "…"}]. Answers may also carry "meta": {"model", "input_tokens",
    # "output_tokens", "estimated", "cost_usd", "elapsed"}. Old chats have no "meta".
    # A user message with images also has "images": [{"name", "media_type", "size", "sha256"}]:
    # a reference only, never the image data. Old chats have no "images".
    messages: list[dict] = field(default_factory=list)
    # Set on a chat made by /branch: the id of the chat it was copied from, and how many of that
    # chat's messages it started with. Old chats have neither.
    parent_id: str | None = None
    branch_at: int | None = None

    @property
    def turns(self) -> int:
        return sum(1 for m in self.messages if m.get("role") == "user")


def chats_dir() -> Path:
    return data_dir() / "chats"


def new_record(model: str, system: str = "") -> ChatRecord:
    while True:
        chat_id = secrets.token_hex(3)
        if not (chats_dir() / f"{chat_id}.json").exists():
            return ChatRecord(id=chat_id, model=model, system=system)


def make_title(text: str, limit: int = 60) -> str:
    line = " ".join(text.split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def _drops_text(old: ChatRecord | None, new: ChatRecord) -> bool:
    """True if saving `new` over `old` removes or rewrites any message text."""
    if old is None:
        return False
    before = [m.get("content") for m in old.messages]
    after = [m.get("content") for m in new.messages]
    return after[: len(before)] != before


def save(record: ChatRecord, index_dirty: list[bool] | None = None) -> None:
    """Write a chat. If this save removed text and the search index may still hold it, append
    True to `index_dirty` so the caller can warn."""
    record.updated = time.time()
    if not record.title:
        first = next((m["content"] for m in record.messages if m.get("role") == "user"), "")
        record.title = make_title(first) or "Untitled chat"
    path = chats_dir() / f"{record.id}.json"
    old = _read(path) if index_dirty is not None and path.exists() else None
    atomic_write(path, json.dumps(asdict(record), ensure_ascii=False).encode("utf-8"))
    if not _index_update(path, record) and _drops_text(old, record) and index_dirty is not None:
        index_dirty.append(True)


def _read(path: Path) -> ChatRecord | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return ChatRecord(**{k: data[k] for k in ChatRecord.__dataclass_fields__ if k in data})
    except (OSError, ValueError, TypeError, KeyError):
        return None


def list_all() -> list[ChatRecord]:
    folder = chats_dir()
    if not folder.is_dir():
        return []
    records = [r for p in folder.glob("*.json") if (r := _read(p))]
    return sorted(records, key=lambda r: r.updated, reverse=True)


def recent(limit: int = 8) -> list[ChatRecord]:
    """The newest saved chats, reading only `limit` files (cheap with thousands of chats)."""
    folder = chats_dir()
    if not folder.is_dir():
        return []
    try:
        files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    records = [r for p in files[: limit * 2] if (r := _read(p))]
    return sorted(records, key=lambda r: r.updated, reverse=True)[:limit]


def latest() -> ChatRecord | None:
    records = list_all()
    return records[0] if records else None


def find(prefix: str) -> ChatRecord:
    prefix = prefix.strip().lower()
    if not prefix:
        raise HistoryError("Which chat?", hint="See ids with: kunji history")
    matches = [r for r in list_all() if r.id.startswith(prefix)]
    if not matches:
        raise HistoryError(f"No saved chat with id {prefix}.", hint="See ids with: kunji history")
    if len(matches) > 1:
        raise HistoryError(
            f"More than one chat starts with {prefix}.", hint="Type more characters."
        )
    return matches[0]


@dataclass
class Hit:
    record: ChatRecord
    snippet: str
    match: tuple[int, int] | None = None  # where the search text sits in `snippet`, to highlight


def _find(text: str, needle: str) -> tuple[int, int] | None:
    """Where lower-case `needle` sits in `text` (any case), as positions in `text` itself.

    Lower-casing can change a text's length (`İ` becomes two characters), so positions found in
    the lower-cased copy are mapped back to the original characters.
    """
    lowered = text.lower()
    pos = lowered.find(needle)
    if pos == -1:
        return None
    if len(lowered) == len(text):
        return pos, pos + len(needle)
    owner: list[int] = []  # for each lower-cased character, the original character it came from
    for i, char in enumerate(text):
        owner.extend([i] * len(char.lower()))
    return owner[pos], owner[pos + len(needle) - 1] + 1


def _match(record: ChatRecord, needle: str) -> Hit | None:
    """The first place `needle` (already lower case) occurs in a chat: its title, else a message."""
    if span := _find(record.title, needle):
        return Hit(record, record.title, span)
    for m in record.messages:
        content = str(m.get("content", ""))
        if span := _find(content, needle):
            start = max(0, span[0] - 30)
            snippet = ("…" if start else "") + " ".join(content[start : span[1] + 40].split()) + "…"
            return Hit(record, snippet, _find(snippet, needle))
    return None


def search(text: str, limit: int = 30) -> list[Hit]:
    """Chats whose title or messages contain `text` (any case). Uses the search index when it can.

    The index gives the best matches first. Without it (FTS5 missing, a very short search, or any
    index trouble) every chat is read and the newest matches come first.
    """
    needle = text.strip().lower()
    if not needle:
        return []
    if len(needle) >= history_index.MIN_QUERY_CHARS and history_index.available():
        try:
            return _search_indexed(needle, limit)
        except sqlite3.Error as exc:
            _index_failed(exc)
        except OSError:
            pass
    return _search_scan(needle, limit)


def _search_scan(needle: str, limit: int) -> list[Hit]:
    hits: list[Hit] = []
    for record in list_all():
        if hit := _match(record, needle):
            hits.append(hit)
        if len(hits) >= limit:
            break
    return hits


def _search_indexed(needle: str, limit: int) -> list[Hit]:
    folder = chats_dir()
    hits: list[Hit] = []
    with closing(history_index.connect()) as conn:
        history_index.sync(conn, folder, _read)
        for stem in history_index.candidates(conn, needle):
            record = _read(folder / f"{stem}.json")
            # The file is the truth: skip chats that changed or vanished since they were indexed.
            if record and (hit := _match(record, needle)):
                hits.append(hit)
                if len(hits) >= limit:
                    break
    return hits


def _index_failed(exc: sqlite3.Error) -> None:
    """Throw away a damaged index so the next search rebuilds it. A busy one is left alone."""
    if not (isinstance(exc, sqlite3.OperationalError) and "lock" in str(exc).lower()):
        history_index.drop()


def _index_update(path: Path, record: ChatRecord) -> bool:
    """Keep an existing index current after a save. Never fails the save.

    Returns False if the index could not be updated and could not be deleted either, so it may
    still hold text this save removed.

    If the index can't be updated (busy, damaged), it may still hold text this save removed, so it
    is deleted. It is only a cache and is rebuilt by the next search.
    """
    if not history_index.available():
        # An index built by a Python that has FTS5 may still be here; it can't be updated.
        return history_index.drop()
    if not history_index.exists():
        return True
    try:
        with closing(history_index.connect()) as conn:
            history_index.upsert(conn, path, _read)
        return True
    except (sqlite3.Error, OSError):
        return history_index.drop()


def _index_forget(stems: list[str]) -> bool:
    """Remove chats from the index. False if their text may still be in the index file.

    When the index can't be cleaned (locked by another process, damaged), the whole index is
    deleted instead: it is only a cache and is rebuilt by the next search.
    """
    if not stems:
        return True
    if not history_index.available():
        # An index built by a Python that has FTS5 may still hold the text; it can't be edited.
        return history_index.drop()
    if not history_index.exists():
        return True
    try:
        with closing(history_index.connect()) as conn:
            history_index.forget(conn, stems)
        return True
    except (sqlite3.Error, OSError):
        return history_index.drop()


def drop_index() -> None:
    history_index.drop()


def reindex() -> int:
    """Throw the search index away and build it again from the chat files. Returns chats indexed."""
    if not history_index.available():
        raise HistoryError(
            "This computer's SQLite has no full-text search (FTS5).",
            hint="Search still works, it just reads every chat each time.",
        )
    history_index.drop()
    try:
        with closing(history_index.connect()) as conn:
            history_index.sync(conn, chats_dir(), _read)
            return int(conn.execute("SELECT count(*) FROM files").fetchone()[0])
    except (sqlite3.Error, OSError) as exc:
        raise HistoryError(f"Couldn't build the search index: {exc}") from exc


def delete(chat_id: str, index_dirty: list[bool] | None = None) -> ChatRecord:
    """Delete a chat. If its text may remain in the search index, `True` is appended to
    `index_dirty` so the caller can warn."""
    record = find(chat_id)
    (chats_dir() / f"{record.id}.json").unlink(missing_ok=True)
    if not _index_forget([record.id]) and index_dirty is not None:
        index_dirty.append(True)
    return record


def delete_all(index_dirty: list[bool] | None = None) -> int:
    """Delete every chat. If the search index could not be removed, `True` is appended to
    `index_dirty` so the caller can warn."""
    count = 0
    folder = chats_dir()
    if folder.is_dir():
        for path in folder.glob("*.json"):
            path.unlink(missing_ok=True)
            count += 1
    # Nothing is left to search; the index is rebuilt when a chat is saved and searched.
    if not history_index.drop() and index_dirty is not None:
        index_dirty.append(True)
    return count


DURATION_FORMS = "7d (days), 4w (weeks), 6m (months of 30 days), 1y (years of 365 days)"
_UNIT_DAYS = {"d": 1, "w": 7, "m": 30, "y": 365}
_DURATION = re.compile(r"(\d+)([a-z]*)")
MAX_PRUNE_DAYS = 100 * 365  # 100 years: more than any chat history, far below time overflow


def parse_duration(text: str) -> float:
    """Turn '30d', '4w', '6m' or '1y' into seconds. Raises HistoryError for anything else."""
    raw = str(text).strip().lower()
    match = _DURATION.fullmatch(raw)
    if not match or not match.group(2) or match.group(2) not in _UNIT_DAYS:
        raise HistoryError(
            f"Can't read '{text}' as a length of time.",
            hint=f"Use a whole number and a unit: {DURATION_FORMS}.",
        )
    digits = match.group(1).lstrip("0") or "0"
    number = int(digits) if len(digits) <= 9 else MAX_PRUNE_DAYS + 1  # huge: rejected below
    if number <= 0:
        raise HistoryError(
            f"The length of time must be more than zero (got '{text}').",
            hint=f"Examples: {DURATION_FORMS}.",
        )
    days = number * _UNIT_DAYS[match.group(2)]
    if days > MAX_PRUNE_DAYS:
        raise HistoryError(
            f"'{text}' is too long a time (the limit is 100 years).",
            hint=f"Examples: {DURATION_FORMS}.",
        )
    return days * 86400.0


@dataclass
class Stale:
    """A chat file that was older than `cutoff` when it was listed."""

    path: Path  # the file that was actually read, never rebuilt from the id inside it
    record: ChatRecord
    cutoff: float


@dataclass
class PruneResult:
    deleted: int = 0
    skipped: int = 0  # changed since listed (used again), so kept
    failed: list[tuple[Path, str]] = field(default_factory=list)
    index_clean: bool = True  # False: deleted chats' text may still be in the search index


def older_than(seconds: float, keep: tuple[str, ...] | list[str] = ()) -> list[Stale]:
    """Chats whose last activity (`updated`) is more than `seconds` ago, oldest first."""
    folder = chats_dir()
    if not folder.is_dir():
        return []
    cutoff = time.time() - seconds
    found = []
    for path in folder.glob("*.json"):
        record = _read(path)
        if record and record.updated < cutoff and record.id not in keep:
            found.append(Stale(path, record, cutoff))
    return sorted(found, key=lambda s: s.record.updated)


def prune(stale: list[Stale]) -> PruneResult:
    """Delete the listed chat files, unless one was used again since it was listed."""
    result = PruneResult()
    removed: list[str] = []
    folder = chats_dir().resolve()
    for item in stale:
        path = item.path
        if path.parent.resolve() != folder or path.suffix != ".json":
            result.failed.append((path, "not inside the chats folder"))
            continue
        current = _read(path)
        if current is None:
            if path.exists():
                result.failed.append((path, "could not read chat"))
            else:
                result.skipped += 1  # already deleted by someone else
            continue
        if current.updated >= item.cutoff:
            result.skipped += 1  # saved again since we looked
            continue
        try:
            path.unlink()
            result.deleted += 1
            removed.append(path.stem)
        except FileNotFoundError:
            result.skipped += 1
        except OSError as exc:
            result.failed.append((path, exc.strerror or type(exc).__name__))
    result.index_clean = _index_forget(removed)
    return result


def auto_prune(keep_days: int, keep: tuple[str, ...] | list[str] = ()) -> int:
    """Startup clean-up for chat.keep_days. Never raises; 0 means off."""
    if keep_days <= 0 or keep_days > MAX_PRUNE_DAYS:
        return 0
    try:
        return prune(older_than(keep_days * 86400.0, keep)).deleted
    except Exception:
        return 0


def answer_meta_text(meta: object, cfg: Config | None = None) -> str:
    """One small line for an answer's saved details. Empty if there are none (old chats)."""
    if not isinstance(meta, dict):
        return ""
    cfg = cfg or Config.load()
    approx = "~" if meta.get("estimated") else ""
    parts = []
    if meta.get("model"):
        parts.append(str(meta["model"]))
    for key, label in (("input_tokens", "in"), ("output_tokens", "out")):
        value = meta.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            parts.append(f"{approx}{value:,} {label}")
    cost = meta.get("cost_usd")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool):
        parts.append(fmt_money(cfg, float(cost)))
    elif parts:
        parts.append("cost unknown")
    elapsed = meta.get("elapsed")
    if isinstance(elapsed, (int, float)) and not isinstance(elapsed, bool):
        parts.append(f"{elapsed:.1f}s")
    if meta.get("interrupted"):
        parts.append("stopped")
    return " · ".join(parts)


def image_note(message: dict) -> str:
    """'[image: shot.png, 48 KB]' for each image reference saved with a message, else ''."""
    refs = message.get("images")
    if not isinstance(refs, list):
        return ""
    names = []
    for ref in refs:
        if isinstance(ref, dict) and isinstance(ref.get("name"), str):
            size = ref.get("size")
            kb = f", {size / 1000:.0f} KB" if isinstance(size, int) and size >= 0 else ""
            names.append(f"[image: {ref['name']}{kb}]")
    return " ".join(names)


def to_markdown(record: ChatRecord, cfg: Config | None = None) -> str:
    stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(record.created))
    lines = [f"# {record.title}", "", f"{record.model} · {stamp} · id {record.id}", ""]
    for m in record.messages:
        who = "You" if m.get("role") == "user" else "Assistant"
        lines += [f"## {who}", "", str(m.get("content", "")), ""]
        if note := image_note(m):
            lines += [f"*{note}*", ""]
        if m.get("role") != "user" and (line := answer_meta_text(m.get("meta"), cfg)):
            lines += [f"<sub>{line}</sub>", ""]
    return "\n".join(lines)


def to_json(record: ChatRecord) -> str:
    return json.dumps(asdict(record), ensure_ascii=False, indent=2) + "\n"

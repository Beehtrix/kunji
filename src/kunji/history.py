"""Saved conversations. Stored only on this computer, in the data folder (`chats/`).

Turn off with:  kunji config set chat.history false
"""

from __future__ import annotations

import json
import re
import secrets
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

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


def save(record: ChatRecord) -> None:
    record.updated = time.time()
    if not record.title:
        first = next((m["content"] for m in record.messages if m.get("role") == "user"), "")
        record.title = make_title(first) or "Untitled chat"
    atomic_write(
        chats_dir() / f"{record.id}.json",
        json.dumps(asdict(record), ensure_ascii=False).encode("utf-8"),
    )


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


def search(text: str, limit: int = 30) -> list[Hit]:
    needle = text.strip().lower()
    if not needle:
        return []
    hits: list[Hit] = []
    for record in list_all():
        snippet = ""
        if needle in record.title.lower():
            snippet = record.title
        else:
            for m in record.messages:
                content = str(m.get("content", ""))
                pos = content.lower().find(needle)
                if pos != -1:
                    start = max(0, pos - 30)
                    snippet = (
                        ("…" if start else "")
                        + " ".join(content[start : pos + len(needle) + 40].split())
                        + "…"
                    )
                    break
        if snippet:
            hits.append(Hit(record, snippet))
        if len(hits) >= limit:
            break
    return hits


def delete(chat_id: str) -> ChatRecord:
    record = find(chat_id)
    (chats_dir() / f"{record.id}.json").unlink(missing_ok=True)
    return record


def delete_all() -> int:
    count = 0
    folder = chats_dir()
    if folder.is_dir():
        for path in folder.glob("*.json"):
            path.unlink(missing_ok=True)
            count += 1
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
        except FileNotFoundError:
            result.skipped += 1
        except OSError as exc:
            result.failed.append((path, exc.strerror or type(exc).__name__))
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

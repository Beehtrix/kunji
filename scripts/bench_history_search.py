"""Time `history.search` on generated chats.

    python scripts/bench_history_search.py 100 1000 10000 [--keep]

Creates N fake chats in a throwaway KUNJI_HOME (under $TMPDIR) and times three searches:
a rare word, a common word and a word that matches nothing. With the search index
present it also reports the cold build ("cold") and the later searches ("warm").
"""

from __future__ import annotations

import json
import os
import random
import shutil
import sys
import tempfile
import time
from pathlib import Path

WORDS = (
    "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november "
    "oscar papa quebec romeo sierra tango uniform victor whiskey xray yankee zulu python rust "
    "database network server client token cache render parse deploy review budget invoice "
    "weather recipe travel garden music history science planet theory proof matrix vector"
).split()


def make_chats(folder: Path, count: int) -> None:
    rng = random.Random(1234)
    folder.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for i in range(count):
        msgs = []
        for turn in range(rng.randint(2, 6)):
            body = " ".join(rng.choices(WORDS, k=rng.randint(30, 90)))
            if i % 500 == 0 and turn == 1:
                body += " zanzibarquokka"  # rare: about 0.2% of chats
            msgs.append({"role": "user" if turn % 2 == 0 else "assistant", "content": body})
        title = " ".join(msgs[0]["content"].split()[:8])
        data = {
            "id": f"{i:06x}",
            "model": "openai:gpt-4o",
            "created": now - i * 60,
            "updated": now - i * 60,
            "title": title,
            "system": "",
            "messages": msgs,
        }
        (folder / f"{i:06x}.json").write_text(json.dumps(data), encoding="utf-8")


def timed(fn) -> tuple[float, int]:
    start = time.perf_counter()
    result = fn()
    return time.perf_counter() - start, result if isinstance(result, int) else len(result)


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    sizes = [int(a) for a in args] or [100, 1000, 10000]
    root = Path(tempfile.mkdtemp(prefix="kunji-bench-"))
    os.environ["KUNJI_HOME"] = str(root)
    from kunji import history

    indexed = hasattr(history, "reindex")
    print(f"python {sys.version.split()[0]}, index: {'yes' if indexed else 'no (scan only)'}")
    queries = {"rare": "zanzibarquokka", "common": "database", "none": "qqqnotfound"}
    try:
        for n in sizes:
            shutil.rmtree(history.chats_dir(), ignore_errors=True)
            make_chats(history.chats_dir(), n)
            line = [f"{n:>6} chats"]
            if indexed:
                history.drop_index()
                secs, _ = timed(lambda: history.reindex())
                line.append(f"index build {secs * 1000:8.1f} ms")
                history.drop_index()
            for label, q in queries.items():
                times = []
                if indexed:
                    history.drop_index()  # every cold search builds the index from scratch
                secs, found = timed(lambda q=q: history.search(q))
                times.append(secs)
                tag = "cold" if indexed else "scan"
                line.append(f"{label} {tag} {times[0] * 1000:8.1f} ms ({found} hits)")
            if indexed:
                for label, q in queries.items():
                    best = min(timed(lambda q=q: history.search(q))[0] for _ in range(5))
                    line.append(f"{label} warm {best * 1000:7.2f} ms")
            print(" | ".join(line))
    finally:
        if "--keep" not in sys.argv:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()

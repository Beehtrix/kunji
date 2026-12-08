"""Regenerate the hash-pinned CI lock files in requirements/ (needs `uv` on PATH).

    python scripts/lock_requirements.py

runtime.txt and dev.txt come from pyproject.toml; every other file from its matching .in file.
The resolution is universal (Linux, macOS and Windows; Python 3.11+), so one file serves the
whole CI matrix.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQ = ROOT / "requirements"
BASE = ["uv", "pip", "compile", "--quiet", "--universal", "--generate-hashes",
        "--python-version", "3.11", "--no-header", "--upgrade"]


def compile_to(out: Path, *sources: str) -> None:
    cmd = [*BASE, *sources, "-o", str(out.relative_to(ROOT))]
    print(" ".join(cmd))
    subprocess.run(cmd, cwd=ROOT, check=True)


def main() -> int:
    compile_to(REQ / "runtime.txt", "pyproject.toml")
    compile_to(REQ / "dev.txt", "pyproject.toml", "--extra", "dev")
    for src in sorted(REQ.glob("*.in")):
        compile_to(src.with_suffix(".txt"), str(src.relative_to(ROOT)))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Attach local text files to a message (`/file` in chat, `-f` on `ask` and `@prompts`).

Files are read on this computer and sent only to the AI provider you are talking to.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

from kunji.providers.base import ImagePart

MAX_FILE_BYTES = 200_000
MAX_TOTAL_BYTES = 500_000
# Images are refused, not resized (no image library is bundled). 5 MB is the smallest per-image
# limit among the providers we send to (Anthropic); 15 MB and 10 images keep one request sane.
MAX_IMAGE_BYTES = 5_000_000
MAX_IMAGES_TOTAL_BYTES = 15_000_000
MAX_IMAGES = 10
IMAGE_FORMATS = "PNG, JPEG, WebP and GIF"

_LANG = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".jsx": "jsx",
    ".json": "json",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".md": "markdown",
    ".html": "html",
    ".css": "css",
    ".sh": "bash",
    ".ps1": "powershell",
    ".bat": "batch",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".kt": "kotlin",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".hpp": "cpp",
    ".cs": "csharp",
    ".rb": "ruby",
    ".php": "php",
    ".swift": "swift",
    ".sql": "sql",
    ".lua": "lua",
    ".xml": "xml",
    ".csv": "csv",
    ".txt": "text",
    ".log": "text",
    ".sol": "solidity",
    ".dart": "dart",
    ".vue": "vue",
    ".svelte": "svelte",
}


class AttachmentError(Exception):
    pass


def sniff_image(head: bytes) -> str | None:
    """The media type of PNG, JPEG, WebP or GIF data, from its first bytes (never the name)."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    return None


_OTHER_BINARY = (  # recognised only to give a better message than "binary file"
    (b"II*\x00", "TIFF"),
    (b"MM\x00*", "TIFF"),
    (b"%PDF", "PDF"),
)


def _is_bmp(head: bytes, size: int) -> bool:
    """A real BMP header, not just text that starts with "BM" (e.g. `BMAX = 10`)."""
    if len(head) < 18 or not head.startswith(b"BM"):
        return False
    declared = int.from_bytes(head[2:6], "little")
    dib = int.from_bytes(head[14:18], "little")
    return declared == size and head[6:10] == b"\0\0\0\0" and dib in (12, 40, 52, 56, 108, 124)


@dataclass
class Attachment:
    path: Path
    text: str
    size: int
    image: ImagePart | None = None

    @property
    def lang(self) -> str:
        return _LANG.get(self.path.suffix.lower(), "")

    @property
    def display(self) -> str:
        try:
            return str(self.path.relative_to(Path.cwd()))
        except ValueError:
            return str(self.path)


def load(path_str: str) -> Attachment:
    raw = path_str.strip().strip('"').strip("'")
    if not raw:
        raise AttachmentError("No file path given.")
    path = Path(os.path.expandvars(raw)).expanduser()
    if not path.exists():
        raise AttachmentError(f"File not found: {raw}")
    if path.is_dir():
        raise AttachmentError(f"{raw} is a folder. Attach files one by one.")
    return load_path(path.resolve(), raw)


def load_path(path: Path, raw: str | None = None) -> Attachment:
    """Read an already resolved file with the same size and binary rules as `load`."""
    raw = raw or str(path)
    size = path.stat().st_size
    with path.open("rb") as handle:
        head = handle.read(32)
    media_type = sniff_image(head)
    if media_type:
        return _load_image(path, size, media_type)
    kinds = [kind for magic, kind in _OTHER_BINARY if head.startswith(magic)]
    if _is_bmp(head, size):
        kinds.append("BMP")
    for kind in kinds[:1]:
        if kind:
            raise AttachmentError(
                f"{path.name} is a {kind} file. Images must be {IMAGE_FORMATS}; "
                "other files must be text."
            )
    if size > MAX_FILE_BYTES:
        raise AttachmentError(
            f"{path.name} is {size // 1000} KB; the limit is {MAX_FILE_BYTES // 1000} KB per file."
        )
    data = path.read_bytes()
    if b"\x00" in data[:8192]:
        raise AttachmentError(
            f"{path.name} looks like a binary file. Only text files can be attached."
        )
    return Attachment(path, data.decode("utf-8", errors="replace"), size)


def _load_image(path: Path, size: int, media_type: str) -> Attachment:
    if size > MAX_IMAGE_BYTES:
        raise AttachmentError(
            f"{path.name} is {size / 1e6:.1f} MB; images can be up to "
            f"{MAX_IMAGE_BYTES // 1_000_000} MB. Resize or compress it, then attach it again."
        )
    data = path.read_bytes()
    part = ImagePart(path.name, media_type, len(data), hashlib.sha256(data).hexdigest(), data)
    return Attachment(path, "", len(data), part)


def load_many(paths: list[str]) -> list[Attachment]:
    items = [load(p) for p in paths]
    check_total(items)
    return items


def images_of(items: list[Attachment]) -> list[ImagePart]:
    return [a.image for a in items if a.image is not None]


def check_images(pics: list[ImagePart]) -> None:
    if len(pics) > MAX_IMAGES:
        raise AttachmentError(f"At most {MAX_IMAGES} images fit in one message.")
    pic_total = sum(p.size for p in pics)
    if pic_total > MAX_IMAGES_TOTAL_BYTES:
        raise AttachmentError(
            f"Attached images add up to {pic_total // 1_000_000} MB; "
            f"the limit is {MAX_IMAGES_TOTAL_BYTES // 1_000_000} MB."
        )


def check_total(items: list[Attachment]) -> None:
    check_images(images_of(items))
    total = sum(a.size for a in items if a.image is None)
    if total > MAX_TOTAL_BYTES:
        raise AttachmentError(
            f"Attached files add up to {total // 1000} KB; "
            f"the limit is {MAX_TOTAL_BYTES // 1000} KB."
        )


def render(items: list[Attachment]) -> str:
    blocks = []
    for a in items:
        if a.image is not None:
            continue
        fence = "````" if "```" in a.text else "```"
        blocks.append(f"File: {a.display}\n{fence}{a.lang}\n{a.text.rstrip()}\n{fence}")
    return "\n\n".join(blocks)


def with_files(message: str, items: list[Attachment]) -> str:
    files = render(items)
    if not files:
        return message
    return f"{message}\n\n{files}" if message.strip() else files

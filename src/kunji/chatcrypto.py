"""Encrypt saved chats at rest (chat.encrypt). AES-256-GCM from the `cryptography` package.

A chat file is a small JSON envelope:

    {"kunji_chat": 1, "alg": "aes-256-gcm", "id": "a1b2c3", "updated": 1700000000.0,
     "nonce": "<base64>", "ct": "<base64>"}

`id` and `updated` stay readable (sorting, pruning and lookups need them). Everything else in the
chat (title, model, system prompt, messages, created, parent_id, branch_at) is inside `ct`. The
header is passed to GCM as associated data, so editing it, or renaming the file to another chat's
id, makes decryption fail instead of returning someone else's chat.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = 1
ALG = "aes-256-gcm"
KEY_BYTES = 32
NONCE_BYTES = 12


class ChatCryptoError(Exception):
    """The file is not a valid envelope, or the key does not open it."""


def new_key() -> bytes:
    return AESGCM.generate_key(bit_length=256)


def encode_key(key: bytes) -> str:
    return base64.b64encode(key).decode("ascii")


def decode_key(text: str) -> bytes:
    """Turn a base64 string back into a 32-byte key. Raises ChatCryptoError if it isn't one."""
    try:
        key = base64.b64decode(text.strip().encode("ascii"), validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ChatCryptoError("The chat key is not valid base64.") from exc
    if len(key) != KEY_BYTES:
        raise ChatCryptoError(f"The chat key must be {KEY_BYTES} bytes (got {len(key)}).")
    return key


def is_envelope(data: Any) -> bool:
    return isinstance(data, dict) and "kunji_chat" in data


def _header(env: dict[str, Any]) -> bytes:
    head = {k: env.get(k) for k in ("kunji_chat", "alg", "id", "updated")}
    return json.dumps(head, sort_keys=True, separators=(",", ":")).encode("utf-8")


def encrypt(record: dict[str, Any], key: bytes) -> bytes:
    """The file contents for `record` (a dict with at least `id` and `updated`)."""
    secret = {k: v for k, v in record.items() if k not in ("id", "updated")}
    env: dict[str, Any] = {
        "kunji_chat": VERSION,
        "alg": ALG,
        "id": record["id"],
        "updated": record["updated"],
    }
    nonce = os.urandom(NONCE_BYTES)
    plain = json.dumps(secret, ensure_ascii=False).encode("utf-8")
    ct = AESGCM(key).encrypt(nonce, plain, _header(env))
    env["nonce"] = base64.b64encode(nonce).decode("ascii")
    env["ct"] = base64.b64encode(ct).decode("ascii")
    return json.dumps(env).encode("utf-8")


def decrypt(env: Any, key: bytes, expect_id: str | None = None) -> dict[str, Any]:
    """The chat as a dict. Raises ChatCryptoError for a wrong key, damage or a header edit."""
    if not is_envelope(env) or env.get("kunji_chat") != VERSION or env.get("alg") != ALG:
        raise ChatCryptoError("Not a chat this version of kunji can open.")
    if expect_id is not None and env.get("id") != expect_id:
        raise ChatCryptoError("The file name does not match the chat inside.")
    try:
        nonce = base64.b64decode(str(env["nonce"]), validate=True)
        ct = base64.b64decode(str(env["ct"]), validate=True)
        if len(nonce) != NONCE_BYTES:
            raise ValueError("nonce")
        plain = AESGCM(key).decrypt(nonce, ct, _header(env))
        data = json.loads(plain.decode("utf-8"))
    except (KeyError, ValueError, binascii.Error, InvalidTag) as exc:
        raise ChatCryptoError("Wrong key, or the chat file is damaged.") from exc
    if not isinstance(data, dict):
        raise ChatCryptoError("Wrong key, or the chat file is damaged.")
    data["id"] = env["id"]
    data["updated"] = env["updated"]
    return data

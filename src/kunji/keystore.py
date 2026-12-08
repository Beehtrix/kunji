"""API key storage.

Keys are stored only in the operating system's credential store (Windows Credential
Manager, macOS Keychain, Secret Service on Linux) or read from environment variables.
Kunji never writes keys to its config file and never sends them anywhere except the
provider's own API.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from urllib.parse import quote, quote_plus

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from kunji import chatcrypto
from kunji.constants import KEYRING_SERVICE


class KeyStoreError(Exception):
    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


_FRIENDLY_BACKENDS = {
    "WinVaultKeyring": "Windows Credential Manager",
    "Keyring": "macOS Keychain",  # keyring.backends.macOS.Keyring
    "SecretServiceKeyring": "Secret Service (GNOME Keyring / KWallet)",
    "DBusKeyring": "KWallet",
    "LibSecretKeyring": "libsecret",
}


def backend_name() -> str:
    kr = keyring.get_keyring()
    cls = type(kr)
    if cls.__module__.endswith("fail"):
        return "none available"
    if cls.__name__ == "Keyring" and "macOS" not in cls.__module__:
        return cls.__module__.rsplit(".", 1)[-1]
    return _FRIENDLY_BACKENDS.get(cls.__name__, cls.__name__)


def backend_available() -> bool:
    return not type(keyring.get_keyring()).__module__.endswith("fail")


def env_names(provider_id: str, extra: tuple[str, ...] = ()) -> tuple[str, ...]:
    return (*extra, f"KUNJI_{provider_id.upper().replace('-', '_')}_API_KEY")


def get_key(provider_id: str, extra_env: tuple[str, ...] = ()) -> tuple[str | None, str]:
    """Return (key, source). Environment variables win so CI and scripts stay simple."""
    for name in env_names(provider_id, extra_env):
        value = os.environ.get(name)
        if value:
            return value.strip(), f"env:{name}"
    if not backend_available():
        return None, "none"
    try:
        value = keyring.get_password(KEYRING_SERVICE, provider_id)
    except KeyringError:
        return None, "none"
    return (value, "keychain") if value else (None, "none")


def set_key(provider_id: str, value: str) -> None:
    value = value.strip()
    if not value:
        raise KeyStoreError("The API key is empty.")
    if not backend_available():
        raise KeyStoreError(
            "No secure OS keychain is available on this system.",
            hint=f"Set an environment variable instead, e.g. "
            f"{env_names(provider_id)[-1]}=... (Linux: install gnome-keyring or KWallet).",
        )
    try:
        keyring.set_password(KEYRING_SERVICE, provider_id, value)
    except KeyringError as exc:
        raise KeyStoreError(f"Could not save the key to the keychain: {exc}") from exc


def delete_key(provider_id: str) -> bool:
    if not backend_available():
        return False
    try:
        keyring.delete_password(KEYRING_SERVICE, provider_id)
        return True
    except PasswordDeleteError:
        return False
    except KeyringError as exc:
        raise KeyStoreError(f"Could not delete the key: {exc}") from exc


# Chat encryption key -------------------------------------------------------------
# One random 32-byte key for saved chats (chat.encrypt). It lives only in the keychain, under an
# account name that can't be a provider id, or in KUNJI_CHAT_KEY (base64) where there is no
# keychain. It is never written next to the chats and never printed except by
# `kunji history key export`.

CHAT_KEY_ACCOUNT = "_chat_key"
CHAT_KEY_ENV = "KUNJI_CHAT_KEY"
_chat_key_lock = threading.Lock()
_CREATE_SETTLE_SECONDS = 0.2


def _decode_chat_key(text: str, where: str) -> bytes:
    try:
        return chatcrypto.decode_key(text)
    except chatcrypto.ChatCryptoError as exc:
        raise KeyStoreError(
            f"The chat key in {where} is not usable: {exc}",
            hint="It must be 32 random bytes, base64 encoded.",
        ) from exc


def chat_key_source() -> str:
    """'env', 'keychain' or 'none': where the chat key would come from (the key is not read)."""
    if os.environ.get(CHAT_KEY_ENV, "").strip():
        return "env"
    if not backend_available():
        return "none"
    try:
        return "keychain" if keyring.get_password(KEYRING_SERVICE, CHAT_KEY_ACCOUNT) else "none"
    except KeyringError:
        return "none"


def _stored_chat_key() -> str | None:
    """The keychain entry, whatever KUNJI_CHAT_KEY says. None only when it is known to be absent;
    a keychain that can't be read raises, so a failed read is never taken for "no key"."""
    if not backend_available():
        return None
    try:
        return keyring.get_password(KEYRING_SERVICE, CHAT_KEY_ACCOUNT) or None
    except KeyringError as exc:
        raise KeyStoreError(
            f"Could not read the chat key from the keychain: {exc}",
            hint="Try again once the keychain is unlocked and available.",
        ) from exc


def chat_key_in_keychain() -> bool:
    """True if the keychain holds a chat key, whatever KUNJI_CHAT_KEY says."""
    return _stored_chat_key() is not None


def get_chat_key() -> bytes | None:
    """The chat key, or None if there is none. The environment variable wins over the keychain.

    Raises KeyStoreError if the keychain can't be read, since absence isn't established then."""
    value = os.environ.get(CHAT_KEY_ENV, "").strip()
    if value:
        return _decode_chat_key(value, CHAT_KEY_ENV)
    stored = _stored_chat_key()
    return _decode_chat_key(stored, "the keychain") if stored else None


def create_chat_key() -> bytes:
    """Return the chat key, making and storing one if there is none yet.

    The keychain has no set-if-absent, so this checks, stores, waits briefly and reads back, and
    uses whatever is stored then. That makes two processes enabling encryption at the same moment
    very likely to agree, but not certain; enable it once before running several kunji at once.
    """
    with _chat_key_lock:
        existing = get_chat_key()
        if existing:
            return existing
        if not backend_available():
            raise KeyStoreError(
                "No secure OS keychain is available to keep the chat key in.",
                hint=f"Set {CHAT_KEY_ENV} to a base64 key of 32 bytes instead "
                '(make one with: python -c "import os,base64;'
                'print(base64.b64encode(os.urandom(32)).decode())").',
            )
        try:
            keyring.set_password(
                KEYRING_SERVICE, CHAT_KEY_ACCOUNT, chatcrypto.encode_key(chatcrypto.new_key())
            )
        except KeyringError as exc:
            raise KeyStoreError(f"Could not save the chat key to the keychain: {exc}") from exc
        time.sleep(_CREATE_SETTLE_SECONDS)
        key = get_chat_key()
        if key is None:
            raise KeyStoreError("The chat key was saved but could not be read back.")
        return key


def export_chat_key(from_keychain: bool = False) -> str:
    """The chat key as base64, for a backup. Raises KeyStoreError if there is none.

    With from_keychain=True the key stored in the keychain is exported even when KUNJI_CHAT_KEY
    holds a different one, which is the key to save before replacing the stored key."""
    if from_keychain:
        stored = _stored_chat_key()
        key = _decode_chat_key(stored, "the keychain") if stored else None
    else:
        key = get_chat_key()
    if key is None:
        raise KeyStoreError(
            "There is no chat key.", hint="Turn on: kunji config set chat.encrypt true"
        )
    return chatcrypto.encode_key(key)


def import_chat_key(text: str, replace: bool = False) -> None:
    """Store a key from a backup in the keychain.

    A different key already in the keychain is only replaced with replace=True, since chats
    encrypted under the old one could then no longer be opened.
    """
    key = _decode_chat_key(text, "the text you gave")
    if not backend_available():
        raise KeyStoreError(
            "No secure OS keychain is available to keep the chat key in.",
            hint=f"Set {CHAT_KEY_ENV} to the key instead.",
        )
    if not replace:
        # The keychain itself is checked, whatever KUNJI_CHAT_KEY says: removing the variable
        # later would otherwise reveal a key that chats were encrypted under and that is now gone.
        stored = _stored_chat_key()  # unreadable: refuse rather than risk replacing it
        current = _decode_chat_key(stored, "the keychain") if stored else None
        if current is not None and current != key:
            raise KeyStoreError(
                "A different chat key is already in the keychain.",
                hint="Chats encrypted under it would lock. Export it first (kunji history key "
                "export --from keychain; plain export gives KUNJI_CHAT_KEY if that is set), "
                "then repeat with --force to replace it.",
            )
    try:
        keyring.set_password(KEYRING_SERVICE, CHAT_KEY_ACCOUNT, chatcrypto.encode_key(key))
    except KeyringError as exc:
        raise KeyStoreError(f"Could not save the chat key to the keychain: {exc}") from exc


def delete_chat_key() -> bool:
    """Remove the key from the keychain. True if there was one."""
    return delete_key(CHAT_KEY_ACCOUNT)


def mask(value: str | None) -> str:
    if not value:
        return "—"
    if len(value) < 12:
        return "•" * 8
    return f"{value[:6]}{'•' * 8}{value[-4:]}"


def _spellings(secret: str) -> list[str]:
    """The secret as it can appear inside other text: raw, JSON-escaped, URL-encoded."""
    forms = [
        secret,
        json.dumps(secret)[1:-1],
        quote(secret, safe=""),
        quote(secret),
        quote_plus(secret),
    ]
    return sorted(set(forms), key=len, reverse=True)


def _char_pattern(token: str) -> str:
    """Regex for one character of a spelling; the hex digits of a %XX escape match in any case."""
    if len(token) == 3 and token[0] == "%":
        return "%" + "".join(f"[{c.lower()}{c.upper()}]" if c.isalpha() else c for c in token[1:])
    return re.escape(token)


def redact(text: str, *secrets: str | None) -> str:
    """Remove secrets from any text before it is shown or logged.

    Catches the key as is, JSON-escaped, URL-encoded, and wrapped onto a new line (a provider
    or terminal that breaks a long token leaves a newline and indent inside it).
    """
    for secret in secrets:
        if not secret or len(secret) < 8:
            continue
        replacement = mask(secret)
        for form in _spellings(secret):
            tokens = re.findall(r"%[0-9A-Fa-f]{2}|.", form, re.DOTALL)
            wrapped = r"(?:\r?\n[ \t]*)?".join(_char_pattern(tok) for tok in tokens)
            text = re.sub(wrapped, lambda _m, r=replacement: r, text)
    return text

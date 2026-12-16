"""API key storage.

Keys are stored in the operating system's credential store (Windows Credential Manager,
macOS Keychain, Secret Service on Linux), or, when `keys.backend = "file"`, in an encrypted
file in the data folder. They can also be read from environment variables. Kunji never
writes keys to its config file and never sends them anywhere except the provider's own API.
"""

from __future__ import annotations

import getpass
import json
import os
import re
import secrets
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote, quote_plus

import keyring
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from keyring.errors import KeyringError, PasswordDeleteError

from kunji import chatcrypto
from kunji.config import Config, ConfigError, atomic_write, data_dir
from kunji.constants import KEYRING_SERVICE
from kunji.i18n import t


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


# --- Encrypted file backend -----------------------------------------------------------------
# File layout: MAGIC | log2(n) | r | p | salt (16) | nonce (12) | AES-256-GCM ciphertext+tag.
# Everything before the ciphertext is authenticated as associated data. The plaintext is a
# JSON object {provider_id: key}. The passphrase is never written anywhere.

# The name of an environment variable, not a secret.
PASSPHRASE_ENV = "KUNJI_KEYS_PASSPHRASE"  # noqa: S105
BACKENDS = ("keychain", "file")
_MAGIC = b"KUNJIKEY1"
_SALT_LEN = 16
_NONCE_LEN = 12
_LOG2_N = 17  # scrypt n = 2**17, r = 8, p = 1 (about 128 MiB, a few tenths of a second)
_R = 8
_P = 1
_MAX_LOG2_N = 20  # refuse absurd parameters from a tampered file
_HEADER_LEN = len(_MAGIC) + 3 + _SALT_LEN + _NONCE_LEN


def keys_file() -> Path:
    return data_dir() / "keys.enc"


def configured_backend() -> str:
    """The backend chosen with keys.backend; anything unknown or unreadable means keychain."""
    try:
        value = Config.load().get("keys.backend", "keychain")
    except ConfigError:
        return "keychain"
    return value if value in BACKENDS else "keychain"


@dataclass
class _Session:
    """Passphrase and derived key for this process only; never persisted."""

    passphrase: str | None = None
    salt: bytes = b""
    params: tuple[int, int, int] = (0, 0, 0)
    key: bytes = b""


_session = _Session()


def forget_passphrase() -> None:
    global _session
    _session = _Session()


def _passphrase(creating: bool) -> str:
    if _session.passphrase:
        return _session.passphrase
    value = os.environ.get(PASSPHRASE_ENV)
    if not value:
        if not (sys.stdin.isatty() and sys.stderr.isatty()):
            raise KeyStoreError(
                t("keystore.passphrase_needed"),
                hint=t("keystore.passphrase_needed_hint", env=PASSPHRASE_ENV),
            )
        value = getpass.getpass(t("keystore.prompt"))
        if creating:
            if not value:
                raise KeyStoreError(t("keystore.passphrase_empty"))
            if getpass.getpass(t("keystore.prompt_repeat")) != value:
                raise KeyStoreError(t("keystore.passphrase_mismatch"))
    if not value:
        raise KeyStoreError(t("keystore.passphrase_empty"))
    _session.passphrase = value
    return value


def _derive(passphrase: str, salt: bytes, params: tuple[int, int, int]) -> bytes:
    if _session.key and _session.salt == salt and _session.params == params:
        return _session.key
    log2n, r, p = params
    key = Scrypt(salt=salt, length=32, n=2**log2n, r=r, p=p).derive(passphrase.encode("utf-8"))
    _session.salt, _session.params, _session.key = salt, params, key
    return key


def _wrong(detail: str = "") -> KeyStoreError:
    return KeyStoreError(
        t("keystore.wrong") + detail,
        hint=t("keystore.unchanged_file", path=str(keys_file())),
    )


def _read_file(*, creating: bool = False) -> dict[str, str]:
    path = keys_file()
    try:
        blob = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise KeyStoreError(t("keystore.read_failed", error=str(exc))) from exc
    if len(blob) <= _HEADER_LEN + 16 or not blob.startswith(_MAGIC):
        raise KeyStoreError(
            t("keystore.bad_format"),
            hint=t("keystore.unchanged_file", path=str(path)),
        )
    off = len(_MAGIC)
    params = (blob[off], blob[off + 1], blob[off + 2])
    if not (10 <= params[0] <= _MAX_LOG2_N and 1 <= params[1] <= 32 and 1 <= params[2] <= 16):
        raise _wrong()
    header, ciphertext = blob[:_HEADER_LEN], blob[_HEADER_LEN:]
    salt = header[off + 3 : off + 3 + _SALT_LEN]
    nonce = header[off + 3 + _SALT_LEN :]
    key = _derive(_passphrase(creating), salt, params)
    try:
        plain = AESGCM(key).decrypt(nonce, ciphertext, header)
    except InvalidTag:
        # Forget what we cached so the next attempt asks again (or re-reads the env var).
        forget_passphrase()
        raise _wrong() from None
    try:
        data = json.loads(plain)
    except ValueError:
        raise _wrong() from None
    if not isinstance(data, dict):
        raise _wrong()
    return {str(k): str(v) for k, v in data.items()}


def _write_file(data: dict[str, str]) -> None:
    passphrase = _passphrase(creating=not keys_file().exists())
    if _session.key and _session.salt:
        salt, params = _session.salt, _session.params
    else:
        salt, params = secrets.token_bytes(_SALT_LEN), (_LOG2_N, _R, _P)
    key = _derive(passphrase, salt, params)
    nonce = secrets.token_bytes(_NONCE_LEN)  # fresh for every write
    header = _MAGIC + bytes(params) + salt + nonce
    plain = json.dumps(data, sort_keys=True).encode("utf-8")
    try:
        atomic_write(keys_file(), header + AESGCM(key).encrypt(nonce, plain, header))
    except OSError as exc:
        raise KeyStoreError(t("keystore.save_failed", error=str(exc))) from exc


def unlock() -> None:
    """Ask for the passphrase now (so a prompt never appears in the middle of a spinner).

    A wrong passphrase raises KeyStoreError. Does nothing for the keychain backend.
    """
    if configured_backend() == "file":
        _read_file(creating=True)
        if not keys_file().exists():
            _passphrase(creating=True)


def backend_name() -> str:
    if configured_backend() == "file":
        return t("keys.where.file")
    return _keychain_name()


def _keychain_name() -> str:
    kr = keyring.get_keyring()
    cls = type(kr)
    if cls.__module__.endswith("fail"):
        return "none available"
    if cls.__name__ == "Keyring" and "macOS" not in cls.__module__:
        return cls.__module__.rsplit(".", 1)[-1]
    return _FRIENDLY_BACKENDS.get(cls.__name__, cls.__name__)


def backend_available() -> bool:
    if configured_backend() == "file":
        return True
    return _keychain_available()


def _keychain_available() -> bool:
    return not type(keyring.get_keyring()).__module__.endswith("fail")


def env_names(provider_id: str, extra: tuple[str, ...] = ()) -> tuple[str, ...]:
    return (*extra, f"KUNJI_{provider_id.upper().replace('-', '_')}_API_KEY")


def get_key(provider_id: str, extra_env: tuple[str, ...] = ()) -> tuple[str | None, str]:
    """Return (key, source). Environment variables win so CI and scripts stay simple."""
    for name in env_names(provider_id, extra_env):
        value = os.environ.get(name)
        if value:
            return value.strip(), f"env:{name}"
    if configured_backend() == "file":
        value = _read_file().get(provider_id)
        return (value, "file") if value else (None, "none")
    if not _keychain_available():
        return None, "none"
    try:
        value = keyring.get_password(KEYRING_SERVICE, provider_id)
    except KeyringError:
        return None, "none"
    return (value, "keychain") if value else (None, "none")


def set_key(provider_id: str, value: str) -> None:
    value = value.strip()
    if not value:
        raise KeyStoreError(t("keystore.key_empty"))
    if configured_backend() == "file":
        data = _read_file(creating=True)
        data[provider_id] = value
        _write_file(data)
        return
    if not _keychain_available():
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
    if configured_backend() == "file":
        data = _read_file()
        if provider_id not in data:
            return False
        del data[provider_id]
        _write_file(data)
        return True
    if not _keychain_available():
        return False
    try:
        keyring.delete_password(KEYRING_SERVICE, provider_id)
        return True
    except PasswordDeleteError:
        return False
    except KeyringError as exc:
        raise KeyStoreError(f"Could not delete the key: {exc}") from exc


def migrate(provider_ids: list[str], target: str) -> tuple[list[str], list[str]]:
    """Copy stored keys to `target` ("file" or "keychain") and verify they read back identical.

    Returns (moved, missing). Nothing is removed here: the caller saves keys.backend and then
    calls remove_old_copies(), so a failed save leaves the old store intact and in use.
    """
    if target not in BACKENDS:
        raise KeyStoreError(t("keystore.unknown_store", target=target))
    source = "keychain" if target == "file" else "file"
    if target == "keychain" and not _keychain_available():
        raise KeyStoreError(
            t("keystore.no_keychain"),
            hint=t("keystore.no_keychain_migrate_hint"),
        )
    if source == "file":
        old = _read_file()
    else:
        old = {}
        if _keychain_available():
            for pid in provider_ids:
                try:
                    value = keyring.get_password(KEYRING_SERVICE, pid)
                except KeyringError as exc:
                    # An unreadable key is not a missing key: stop before changing anything.
                    raise KeyStoreError(
                        t("keystore.keychain_read_failed", name=pid, error=str(exc))
                    ) from exc
                if value:
                    old[pid] = value
    wanted = {pid: old[pid] for pid in provider_ids if pid in old}
    if source == "file":  # also move keys for providers no longer in the config
        wanted = dict(old)
    if target == "file":
        data = _read_file(creating=True)
        data.update(wanted)
        _write_file(data)
        if _read_file() != data:
            raise KeyStoreError(t("keystore.readback_file"))
    else:
        for pid, value in wanted.items():
            try:
                keyring.set_password(KEYRING_SERVICE, pid, value)
                if keyring.get_password(KEYRING_SERVICE, pid) != value:
                    raise KeyStoreError(t("keystore.readback_keychain"))
            except KeyringError as exc:
                raise KeyStoreError(t("keystore.keychain_save_failed", error=str(exc))) from exc
    missing = [pid for pid in provider_ids if pid not in wanted]
    return list(wanted), missing


def remove_old_copies(moved: list[str], target: str) -> list[str]:
    """Delete the copies left in the store `target` replaced. Call after the new backend is saved.

    Returns what could not be removed (provider ids, or the keys file path), so the caller can
    say so instead of claiming the old copies are gone.
    """
    kept: list[str] = []
    if target == "file":
        for pid in moved:
            try:
                keyring.delete_password(KEYRING_SERVICE, pid)
            except PasswordDeleteError:
                pass  # already gone
            except KeyringError:
                kept.append(pid)
    else:
        try:
            keys_file().unlink()
        except FileNotFoundError:
            pass
        except OSError:
            kept.append(str(keys_file()))
    return kept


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
        if secret in replacement:
            replacement = next(c for c in "•▪◦" if c not in secret) * 8
        for form in _spellings(secret):
            tokens = re.findall(r"%[0-9A-Fa-f]{2}|.", form, re.DOTALL)
            wrapped = r"(?:\r?\n[ \t]*)?".join(_char_pattern(tok) for tok in tokens)
            pattern = re.compile(wrapped)
            for _ in range(100):
                new = pattern.sub(lambda _m, r=replacement: r, text)
                if new == text:
                    break
                text = new
                if not pattern.search(text):
                    break
            else:
                # A secret made of repeated characters can re-form across two masks.
                fill = next(c for c in "•▪◦" if c not in secret)
                text = pattern.sub(lambda _m, r=fill * 8: r, text)
    return text

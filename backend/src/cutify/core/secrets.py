"""Encryption for stored secrets (integration tokens, API keys).

Values are encrypted with Fernet (AES-128-CBC + HMAC-SHA256). The key comes from
`CUTIFY_SECRET_KEY` when it is set (server mode), otherwise from `<data>/secret.key`,
which is created on first use (local mode). Losing the key only means connecting the
integrations again: nothing else depends on it.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from cutify.core.config import get_settings

DEFAULT_SECRET = "change-me"  # noqa: S105 - the placeholder in Settings, not a secret
KEY_FILE = "secret.key"


class SecretError(Exception):
    """A stored secret can't be read (the key changed or the data is damaged)."""


def _key_file(data_dir: Path) -> bytes:
    path = data_dir / KEY_FILE
    if path.exists():
        return path.read_bytes().strip()
    data_dir.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    # created only by its owner (0600 on POSIX; Windows keeps the user-profile ACL)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key)
    return key


@lru_cache(maxsize=4)
def _fernet(secret: str, data_dir: str) -> Fernet:
    if secret and secret != DEFAULT_SECRET:
        key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    else:
        key = _key_file(Path(data_dir))
    return Fernet(key)


def fernet() -> Fernet:
    s = get_settings()
    return _fernet(s.secret_key.get_secret_value(), str(s.resolved_data_dir))


def seal(value: dict[str, Any]) -> bytes:
    return fernet().encrypt(json.dumps(value, separators=(",", ":")).encode("utf-8"))


def unseal(blob: bytes | None) -> dict[str, Any]:
    if not blob:
        return {}
    try:
        out = json.loads(fernet().decrypt(blob))
    except (InvalidToken, ValueError) as e:
        raise SecretError("the stored secret can't be read; connect the integration again") from e
    return out if isinstance(out, dict) else {}


def clear_cache() -> None:
    _fernet.cache_clear()

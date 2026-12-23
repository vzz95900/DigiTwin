"""Fernet symmetric encryption helpers for connector secrets stored at rest."""
import base64
import hashlib
import json

from cryptography.fernet import Fernet
from django.conf import settings


def _get_fernet() -> Fernet:
    raw_key = getattr(settings, "DIGITWIN_ENCRYPTION_KEY", "") or ""
    if raw_key:
        key_bytes = raw_key.encode("utf-8")
    else:
        # Dev-only deterministic fallback derived from SECRET_KEY so local setup
        # works immediately. Production deployments should set DIGITWIN_ENCRYPTION_KEY.
        digest = hashlib.sha256(settings.SECRET_KEY.encode("utf-8")).digest()
        key_bytes = base64.urlsafe_b64encode(digest)
    return Fernet(key_bytes)


def encrypt_json(payload: dict) -> bytes:
    serialized = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return _get_fernet().encrypt(serialized)


def decrypt_json(token: bytes | memoryview | None) -> dict:
    if not token:
        return {}
    raw = bytes(token)
    decrypted = _get_fernet().decrypt(raw)
    return json.loads(decrypted.decode("utf-8"))

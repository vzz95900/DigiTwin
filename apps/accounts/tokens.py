"""Stateless, tamper-proof email verification tokens using Django's TimestampSigner."""
from __future__ import annotations

from django.core.signing import BadSignature, SignatureExpired, TimestampSigner

SIGNER = TimestampSigner(salt="digitwin.email.verify.v1")
DEFAULT_MAX_AGE_SECONDS = 60 * 60 * 24  # 24 hours


def make_email_verification_token(user) -> str:
    payload = f"{user.id}:{user.email.lower()}"
    return SIGNER.sign(payload)


def parse_email_verification_token(token: str, max_age: int = DEFAULT_MAX_AGE_SECONDS) -> tuple[str, str]:
    """Return (user_id, email) or raise ValueError if expired/invalid."""
    try:
        raw = SIGNER.unsign(token, max_age=max_age)
    except SignatureExpired as exc:
        raise ValueError("This verification link has expired. Please request a new one.") from exc
    except BadSignature as exc:
        raise ValueError("This verification link is invalid.") from exc

    if ":" not in raw:
        raise ValueError("Malformed verification token.")
    user_id, email = raw.split(":", 1)
    return user_id, email

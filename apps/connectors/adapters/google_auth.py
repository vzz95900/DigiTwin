"""Shared Google OAuth token refresh helper for Gmail & Google Calendar live sync."""
from __future__ import annotations

import requests
from django.conf import settings

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"


def get_valid_google_access_token(source) -> str:
    """Return a fresh Google OAuth access token using stored refresh_token if available."""
    cfg = source.get_config()
    refresh_token = (cfg.get("refresh_token") or "").strip()
    access_token = (cfg.get("access_token") or "").strip()

    if refresh_token and getattr(settings, "GOOGLE_CLIENT_ID", "") and getattr(settings, "GOOGLE_CLIENT_SECRET", ""):
        resp = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=15,
        )
        if resp.status_code == 200:
            new_token = resp.json().get("access_token", "")
            if new_token:
                cfg["access_token"] = new_token
                source.set_config(cfg)
                source.save(update_fields=["encrypted_config", "updated_at"])
                return new_token

    if not access_token:
        raise RuntimeError("Missing Google OAuth access token. Reconnect Google on the Sources page.")
    return access_token

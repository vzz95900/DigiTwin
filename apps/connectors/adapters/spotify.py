"""Spotify OAuth recently-played tracks adapter."""
from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import requests
from django.conf import settings

from apps.timeline.models import LifeEvent

from .base import BaseConnector, NormalizedEvent

SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_RECENT_URL = "https://api.spotify.com/v1/me/player/recently-played"


def get_valid_spotify_token(source) -> str:
    cfg = source.get_config()
    refresh_token = (cfg.get("refresh_token") or "").strip()
    access_token = (cfg.get("access_token") or "").strip()
    client_id = getattr(settings, "SPOTIFY_CLIENT_ID", "")
    client_secret = getattr(settings, "SPOTIFY_CLIENT_SECRET", "")

    if refresh_token and client_id and client_secret:
        resp = requests.post(
            SPOTIFY_TOKEN_URL,
            data={"grant_type": "refresh_token", "refresh_token": refresh_token},
            auth=(client_id, client_secret),
            timeout=15,
        )
        if resp.status_code == 200:
            new_tok = resp.json().get("access_token", "")
            if new_tok:
                cfg["access_token"] = new_tok
                source.set_config(cfg)
                source.save(update_fields=["encrypted_config", "updated_at"])
                return new_tok

    if not access_token:
        raise RuntimeError("Missing Spotify access token. Reconnect Spotify on the Sources page.")
    return access_token


def fetch_spotify_recently_played(access_token: str, limit: int = 50) -> list[dict[str, Any]]:
    resp = requests.get(
        SPOTIFY_RECENT_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        params={"limit": min(limit, 50)},
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json().get("items") or []


class SpotifyConnector(BaseConnector):
    """Translates Spotify recently-played payloads into track_played LifeEvents."""

    def parse(self, raw_input: list[dict[str, Any]]) -> tuple[list[NormalizedEvent], list[str]]:
        events: list[NormalizedEvent] = []
        errors: list[str] = []
        owner_tz = ZoneInfo(self.source.owner.timezone)

        for idx, item in enumerate(raw_input):
            try:
                track = item.get("track") or {}
                played_at = item.get("played_at")
                if not played_at or not track:
                    continue
                occurred_at = datetime.fromisoformat(played_at.replace("Z", "+00:00"))
                local_hour = occurred_at.astimezone(owner_tz).hour
                is_late = local_hour >= 23 or local_hour < 4

                title = (track.get("name") or "Unknown Track").strip()
                artists = ", ".join(a.get("name", "") for a in (track.get("artists") or []) if a.get("name"))
                album = (track.get("album") or {}).get("name", "")
                duration_secs = int((track.get("duration_ms") or 0) / 1000)

                tags = ["spotify", "music"]
                if is_late:
                    tags.append("late-night")

                events.append(
                    NormalizedEvent(
                        fingerprint=f"spotify:{track.get('id', title)}:{played_at}",
                        event_type=LifeEvent.EventType.TRACK_PLAYED,
                        occurred_at=occurred_at,
                        title=f"{title}"[:255],
                        summary=f"{artists} — {album}".strip(" —")[:400],
                        duration_seconds=duration_secs,
                        tags=tags,
                        metadata={"artists": artists, "album": album, "is_late_night": is_late},
                        raw_payload=item,
                    )
                )
            except Exception as exc:
                errors.append(f"Spotify item #{idx}: {exc}")

        return events, errors

    def sync_live(self) -> tuple[list[NormalizedEvent], list[str]]:
        token = get_valid_spotify_token(self.source)
        return self.parse(fetch_spotify_recently_played(token))

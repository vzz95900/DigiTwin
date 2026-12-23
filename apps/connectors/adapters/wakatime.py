"""WakaTime live coding-time connector (HTTP Basic auth with encrypted API key)."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import requests

from apps.timeline.models import LifeEvent

from .base import BaseConnector, NormalizedEvent

WAKATIME_SUMMARIES_URL = "https://wakatime.com/api/v1/users/current/summaries"


def fetch_wakatime_summaries(api_key: str, range_name: str = "last_30_days") -> list[dict[str, Any]]:
    resp = requests.get(
        WAKATIME_SUMMARIES_URL,
        params={"range": range_name},
        auth=(api_key.strip(), ""),
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json().get("data") or []


class WakaTimeConnector(BaseConnector):
    """Converts WakaTime daily coding summaries into coding LifeEvents."""

    def parse(self, raw_input: list[dict[str, Any]]) -> tuple[list[NormalizedEvent], list[str]]:
        events: list[NormalizedEvent] = []
        errors: list[str] = []
        owner_tz = ZoneInfo(self.source.owner.timezone)

        for idx, day_obj in enumerate(raw_input):
            try:
                grand = day_obj.get("grand_total") or {}
                total_secs = int(float(grand.get("total_seconds") or 0))
                if total_secs <= 0:
                    continue
                date_str = (day_obj.get("range") or {}).get("date")
                if not date_str:
                    continue
                occurred_at = datetime.strptime(date_str, "%Y-%m-%d").replace(hour=20, tzinfo=owner_tz)
                hours = Decimal(f"{total_secs / 3600.0:.2f}")

                langs = [l.get("name", "") for l in (day_obj.get("languages") or [])[:3] if l.get("name")]
                projects = [p.get("name", "") for p in (day_obj.get("projects") or [])[:3] if p.get("name")]
                top_lang = langs[0] if langs else "Code"

                tags = ["wakatime", "coding", "deep-work"]
                for lang in langs[:2]:
                    tags.append(lang.lower().replace(" ", "-"))

                events.append(
                    NormalizedEvent(
                        fingerprint=f"wakatime:{date_str}",
                        event_type=LifeEvent.EventType.CODING,
                        occurred_at=occurred_at,
                        title=f"Coding — {hours}h ({top_lang})",
                        summary=(
                            f"Projects: {', '.join(projects) or 'General'} · "
                            f"Languages: {', '.join(langs) or 'Mixed'}"
                        ),
                        duration_seconds=total_secs,
                        numeric_value=hours,
                        unit="hours",
                        tags=sorted(set(tags)),
                        metadata={"languages": langs, "projects": projects},
                        raw_payload=day_obj,
                    )
                )
            except Exception as exc:
                errors.append(f"WakaTime day #{idx}: {exc}")

        return events, errors

    def sync_live(self) -> tuple[list[NormalizedEvent], list[str]]:
        cfg = self.source.get_config()
        api_key = (cfg.get("api_key") or "").strip()
        if not api_key:
            return [], ["WakaTime DataSource is missing 'api_key' in config."]
        return self.parse(fetch_wakatime_summaries(api_key))

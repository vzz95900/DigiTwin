"""YouTube Takeout watch-history.json adapter."""
from __future__ import annotations

import json
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from apps.timeline.models import LifeEvent

from .base import BaseConnector, NormalizedEvent


class YouTubeHistoryConnector(BaseConnector):
    """Parses Google Takeout YouTube `watch-history.json` into page_visit LifeEvents."""

    def parse(self, raw_input: str | list[dict[str, Any]]) -> tuple[list[NormalizedEvent], list[str]]:
        records = json.loads(raw_input) if isinstance(raw_input, str) else raw_input
        if not isinstance(records, list):
            return [], ["YouTube watch-history.json must be a JSON array."]

        events: list[NormalizedEvent] = []
        errors: list[str] = []
        owner_tz = ZoneInfo(self.source.owner.timezone)

        for idx, item in enumerate(records[:1000]):
            try:
                raw_title = str(item.get("title") or "").strip()
                if not raw_title:
                    continue
                title = raw_title.removeprefix("Watched ").strip()
                raw_time = item.get("time") or ""
                if not raw_time:
                    continue
                occurred_at = datetime.fromisoformat(raw_time.replace("Z", "+00:00"))
                if occurred_at.tzinfo is None:
                    occurred_at = occurred_at.replace(tzinfo=dt_timezone.utc)

                local_hour = occurred_at.astimezone(owner_tz).hour
                is_late = local_hour >= 23 or local_hour < 4
                subtitles = item.get("subtitles") or []
                channel = subtitles[0].get("name", "") if subtitles and isinstance(subtitles[0], dict) else ""

                tags = ["youtube", "video"]
                if is_late:
                    tags.append("late-night")

                events.append(
                    NormalizedEvent(
                        fingerprint=f"yt:{item.get('titleUrl', title)}:{occurred_at.isoformat()}",
                        event_type=LifeEvent.EventType.PAGE_VISIT,
                        occurred_at=occurred_at,
                        title=title[:255],
                        summary=f"Watched on YouTube" + (f" · {channel}" if channel else ""),
                        duration_seconds=360,  # estimated 6 mins per video
                        numeric_value=Decimal("6"),
                        unit="mins",
                        tags=tags,
                        metadata={"channel": channel, "url": item.get("titleUrl", ""), "is_late_night": is_late},
                        raw_payload=item,
                    )
                )
            except Exception as exc:
                errors.append(f"YouTube entry #{idx}: {exc}")

        return events, errors

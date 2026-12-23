"""Google Calendar API v3 live sync adapter."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import requests

from apps.timeline.models import LifeEvent

from .base import BaseConnector, NormalizedEvent
from .google_auth import get_valid_google_access_token

CALENDAR_EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"


def fetch_google_calendar_events(access_token: str, days_back: int = 90) -> list[dict[str, Any]]:
    time_min = (datetime.now(dt_timezone.utc) - timedelta(days=days_back)).isoformat().replace("+00:00", "Z")
    resp = requests.get(
        CALENDAR_EVENTS_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        params={
            "singleEvents": "true",
            "orderBy": "startTime",
            "timeMin": time_min,
            "maxResults": 250,
        },
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json().get("items") or []


def _parse_gcal_dt(obj: dict[str, Any], default_tz: str) -> tuple[datetime, bool]:
    if obj.get("dateTime"):
        dt = datetime.fromisoformat(obj["dateTime"].replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo(default_tz))
        return dt, False
    if obj.get("date"):
        dt = datetime.strptime(obj["date"], "%Y-%m-%d").replace(hour=9, tzinfo=ZoneInfo(default_tz))
        return dt, True
    raise ValueError("Calendar event missing start time.")


class GoogleCalendarConnector(BaseConnector):
    """Converts Google Calendar API v3 items into meeting LifeEvents."""

    def parse(self, raw_input: list[dict[str, Any]]) -> tuple[list[NormalizedEvent], list[str]]:
        events: list[NormalizedEvent] = []
        errors: list[str] = []
        default_tz = self.source.owner.timezone

        for idx, item in enumerate(raw_input):
            try:
                if item.get("status") == "cancelled":
                    continue
                ev_id = str(item.get("id") or f"idx-{idx}")
                start_dt, all_day = _parse_gcal_dt(item.get("start") or {}, default_tz)
                end_dt, _ = _parse_gcal_dt(item.get("end") or {}, default_tz) if item.get("end") else (start_dt, all_day)
                dur_secs = 0 if all_day else max(0, int((end_dt - start_dt).total_seconds()))
                mins = round(dur_secs / 60)

                title = (item.get("summary") or "Calendar Event").strip()
                desc = (item.get("description") or "").strip()
                location = (item.get("location") or "").strip()
                tags = ["google-calendar", "meeting"]
                low = title.lower()
                if "focus" in low or "deep work" in low:
                    tags.append("deep-work")

                events.append(
                    NormalizedEvent(
                        fingerprint=f"gcal:{ev_id}:{start_dt.isoformat()}",
                        event_type=LifeEvent.EventType.MEETING,
                        occurred_at=start_dt,
                        title=title[:255],
                        summary=(desc or (f"{mins} min · {location}" if location else f"{mins}-minute meeting"))[:500],
                        duration_seconds=dur_secs,
                        numeric_value=Decimal(str(mins)),
                        unit="mins",
                        tags=tags,
                        metadata={"event_id": ev_id, "location": location, "all_day": all_day},
                        raw_payload=item,
                    )
                )
            except Exception as exc:
                errors.append(f"Google Calendar event #{idx}: {exc}")

        return events, errors

    def sync_live(self) -> tuple[list[NormalizedEvent], list[str]]:
        token = get_valid_google_access_token(self.source)
        return self.parse(fetch_google_calendar_events(token))

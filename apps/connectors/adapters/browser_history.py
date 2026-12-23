"""Browser History adapter supporting Chrome/Edge Takeout JSON & SQLite History files."""
from __future__ import annotations

import json
import sqlite3
import tempfile
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from apps.timeline.models import LifeEvent

from .base import BaseConnector, NormalizedEvent

WEBKIT_EPOCH = datetime(1601, 1, 1, tzinfo=dt_timezone.utc)
PRODUCTIVE_DOMAINS = ("github.com", "stackoverflow.com", "docs.", "developer.mozilla.org", "localhost")
DISTRACTING_DOMAINS = ("reddit.com", "x.com", "twitter.com", "instagram.com", "youtube.com", "netflix.com")


def _categorize_domain(url: str) -> tuple[str, list[str]]:
    domain = (urlparse(url).netloc or "").lower().removeprefix("www.")
    tags = ["browser"]
    if any(p in domain for p in PRODUCTIVE_DOMAINS):
        tags.append("productive")
    elif any(d in domain for d in DISTRACTING_DOMAINS):
        tags.append("rabbit-hole")
    return domain, tags


def _parse_sqlite_history(raw_bytes: bytes, limit: int = 500) -> list[dict[str, Any]]:
    with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as tmp:
        tmp.write(raw_bytes)
        tmp_path = Path(tmp.name)
    try:
        conn = sqlite3.connect(str(tmp_path))
        cur = conn.cursor()
        cur.execute(
            "SELECT url, title, last_visit_time, visit_count FROM urls "
            "ORDER BY last_visit_time DESC LIMIT ?",
            (limit,),
        )
        rows = cur.fetchall()
        conn.close()
        out = []
        for url, title, webkit_us, visits in rows:
            dt = WEBKIT_EPOCH + timedelta(microseconds=int(webkit_us or 0))
            out.append({"url": url, "title": title or url, "time_usec": int(dt.timestamp() * 1_000_000), "visits": visits})
        return out
    finally:
        tmp_path.unlink(missing_ok=True)


class BrowserHistoryConnector(BaseConnector):
    """Parses Chrome/Edge/Takeout JSON or SQLite History exports."""

    def parse(self, raw_input: str | bytes | list[dict[str, Any]]) -> tuple[list[NormalizedEvent], list[str]]:
        events: list[NormalizedEvent] = []
        errors: list[str] = []
        owner_tz = ZoneInfo(self.source.owner.timezone)

        if isinstance(raw_input, bytes):
            if raw_input.startswith(b"SQLite format 3"):
                records = _parse_sqlite_history(raw_input)
            else:
                data = json.loads(raw_input.decode("utf-8-sig"))
                records = data.get("Browser History", data) if isinstance(data, dict) else data
        elif isinstance(raw_input, str):
            data = json.loads(raw_input)
            records = data.get("Browser History", data) if isinstance(data, dict) else data
        else:
            records = raw_input

        if not isinstance(records, list):
            return [], ["Browser history file must contain a JSON array or 'Browser History' list."]

        for idx, item in enumerate(records[:1000]):
            try:
                url = str(item.get("url") or "").strip()
                if not url:
                    continue
                title = str(item.get("title") or url).strip()

                if item.get("time_usec"):
                    occurred_at = datetime.fromtimestamp(int(item["time_usec"]) / 1_000_000.0, tz=dt_timezone.utc)
                elif item.get("lastVisitTime"):
                    occurred_at = datetime.fromtimestamp(float(item["lastVisitTime"]) / 1000.0, tz=dt_timezone.utc)
                elif item.get("time"):
                    occurred_at = datetime.fromisoformat(str(item["time"]).replace("Z", "+00:00"))
                else:
                    continue

                local_hour = occurred_at.astimezone(owner_tz).hour
                is_late = local_hour >= 23 or local_hour < 4
                domain, tags = _categorize_domain(url)
                if is_late:
                    tags.append("late-night")

                # Estimate 2 mins browsing per distinct visit entry
                est_secs = 120
                events.append(
                    NormalizedEvent(
                        fingerprint=f"browse:{url}:{occurred_at.isoformat()}",
                        event_type=LifeEvent.EventType.PAGE_VISIT,
                        occurred_at=occurred_at,
                        title=title[:255],
                        summary=f"Visited {domain}" + (" (late-night)" if is_late else ""),
                        duration_seconds=est_secs,
                        numeric_value=Decimal("2"),
                        unit="mins",
                        tags=sorted(set(tags)),
                        metadata={"domain": domain, "url": url[:500], "is_late_night": is_late},
                        raw_payload=item,
                    )
                )
            except Exception as exc:
                errors.append(f"History entry #{idx}: {exc}")

        return events, errors

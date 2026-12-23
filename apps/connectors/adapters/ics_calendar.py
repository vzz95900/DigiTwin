"""Pure-Python RFC 5545 .ics calendar connector (Google Calendar / Outlook / Apple).

Handles folded lines, UTC ('Z'), TZID parameters, all-day dates, and DURATION.
Works with both uploaded .ics files and remote private calendar feed URLs.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests

from apps.timeline.models import LifeEvent

from .base import BaseConnector, NormalizedEvent

DURATION_RE = re.compile(r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$")


def _unfold_ics_lines(raw_text: str) -> list[str]:
    """RFC 5545 line unfolding: lines starting with space/tab continue the previous line."""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    unfolded: list[str] = []
    for line in normalized.split("\n"):
        if line.startswith((" ", "\t")) and unfolded:
            unfolded[-1] += line[1:]
        elif line.strip():
            unfolded.append(line)
    return unfolded


def _unescape_ics_text(value: str) -> str:
    return (
        value.replace("\\n", "\n")
        .replace("\\N", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
    )


def _parse_ics_prop(line: str) -> tuple[str, dict[str, str], str]:
    if ":" not in line:
        return line.upper(), {}, ""
    left, value = line.split(":", 1)
    parts = left.split(";")
    name = parts[0].upper()
    params: dict[str, str] = {}
    for param in parts[1:]:
        if "=" in param:
            k, v = param.split("=", 1)
            params[k.upper()] = v.strip('"')
    return name, params, value


def _parse_ics_dt(value: str, params: dict[str, str], default_tz_name: str) -> tuple[datetime, bool]:
    val = value.strip()
    if params.get("VALUE") == "DATE" or (len(val) == 8 and val.isdigit()):
        d = date(int(val[0:4]), int(val[4:6]), int(val[6:8]))
        return datetime.combine(d, time(9, 0), tzinfo=ZoneInfo(default_tz_name)), True

    if val.endswith("Z"):
        dt = datetime.strptime(val, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt_timezone.utc)
        return dt, False

    tz_name = params.get("TZID", default_tz_name)
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        tz = ZoneInfo(default_tz_name)

    for fmt in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M"):
        try:
            return datetime.strptime(val, fmt).replace(tzinfo=tz), False
        except ValueError:
            continue
    raise ValueError(f"Unsupported ICS datetime: {val}")


def _parse_duration(value: str) -> timedelta | None:
    match = DURATION_RE.match(value.strip().upper())
    if not match:
        return None
    return timedelta(
        days=int(match.group("days") or 0),
        hours=int(match.group("hours") or 0),
        minutes=int(match.group("minutes") or 0),
        seconds=int(match.group("seconds") or 0),
    )


def fetch_ics_url(url: str) -> str:
    resp = requests.get(url.strip(), timeout=20, headers={"User-Agent": "DigiTwin-Personal-OS"})
    resp.raise_for_status()
    return resp.text


class ICSCalendarConnector(BaseConnector):
    """Parses RFC 5545 .ics calendar exports into normalized meeting LifeEvents."""

    def parse(self, raw_input: str) -> tuple[list[NormalizedEvent], list[str]]:
        lines = _unfold_ics_lines(raw_input)
        default_tz = self.source.owner.timezone
        events: list[NormalizedEvent] = []
        errors: list[str] = []

        current: dict[str, tuple[dict[str, str], str]] | None = None
        for idx, line in enumerate(lines):
            upper = line.upper()
            if upper == "BEGIN:VEVENT":
                current = {}
                continue
            if upper == "END:VEVENT" and current is not None:
                try:
                    dtstart_entry = current.get("DTSTART")
                    if not dtstart_entry:
                        current = None
                        continue

                    start_dt, is_all_day = _parse_ics_dt(dtstart_entry[1], dtstart_entry[0], default_tz)
                    summary = _unescape_ics_text(current.get("SUMMARY", ({}, "Calendar Event"))[1]).strip()
                    description = _unescape_ics_text(current.get("DESCRIPTION", ({}, ""))[1]).strip()
                    location = _unescape_ics_text(current.get("LOCATION", ({}, ""))[1]).strip()
                    uid = current.get("UID", ({}, f"{summary}:{start_dt.isoformat()}"))[1].strip()

                    duration_secs = 0 if is_all_day else 1800  # default 30m for timed events missing DTEND
                    if "DTEND" in current:
                        end_dt, _ = _parse_ics_dt(current["DTEND"][1], current["DTEND"][0], default_tz)
                        duration_secs = max(0, int((end_dt - start_dt).total_seconds()))
                    elif "DURATION" in current:
                        delta = _parse_duration(current["DURATION"][1])
                        if delta:
                            duration_secs = max(0, int(delta.total_seconds()))

                    mins = round(duration_secs / 60)
                    tags = ["calendar", "meeting"]
                    low = summary.lower()
                    if "focus" in low or "deep work" in low:
                        tags.append("deep-work")
                    if "1:1" in low or "sync" in low or "standup" in low:
                        tags.append("team-sync")

                    events.append(
                        NormalizedEvent(
                            fingerprint=f"ics:{uid}:{start_dt.isoformat()}",
                            event_type=LifeEvent.EventType.MEETING,
                            occurred_at=start_dt,
                            title=summary[:255],
                            summary=description or (f"{mins} min · {location}" if location else f"{mins}-minute calendar event"),
                            duration_seconds=duration_secs,
                            numeric_value=Decimal(str(mins)),
                            unit="mins",
                            tags=tags,
                            metadata={"uid": uid, "location": location, "all_day": is_all_day},
                            raw_payload={k: v[1] for k, v in current.items()},
                        )
                    )
                except Exception as exc:
                    errors.append(f"VEVENT near line {idx}: {exc}")
                finally:
                    current = None
                continue

            if current is not None:
                name, params, value = _parse_ics_prop(line)
                current[name] = (params, value)

        return events, errors

    def sync_live(self) -> tuple[list[NormalizedEvent], list[str]]:
        config = self.source.get_config()
        feed_url = (config.get("ics_url") or "").strip()
        if not feed_url:
            return [], ["Calendar DataSource is missing 'ics_url' in config."]
        raw_text = fetch_ics_url(feed_url)
        return self.parse(raw_text)

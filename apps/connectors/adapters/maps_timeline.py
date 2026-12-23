"""Google Maps Timeline JSON adapter (Takeout semantic history + on-device Timeline.json)."""
from __future__ import annotations

import json
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal
from typing import Any

from apps.timeline.models import LifeEvent

from .base import BaseConnector, NormalizedEvent


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=dt_timezone.utc)


class GoogleMapsTimelineConnector(BaseConnector):
    """Parses Google Takeout `timelineObjects` or on-device `semanticSegments` JSON."""

    def parse(self, raw_input: str | dict[str, Any]) -> tuple[list[NormalizedEvent], list[str]]:
        data = json.loads(raw_input) if isinstance(raw_input, str) else raw_input
        events: list[NormalizedEvent] = []
        errors: list[str] = []

        # Format A: Classic Google Takeout Semantic Location History
        for idx, obj in enumerate(data.get("timelineObjects") or []):
            try:
                if "placeVisit" in obj:
                    pv = obj["placeVisit"]
                    loc = pv.get("location") or {}
                    dur = pv.get("duration") or {}
                    start_dt = _parse_iso(dur["startTimestamp"])
                    end_dt = _parse_iso(dur.get("endTimestamp", dur["startTimestamp"]))
                    mins = max(1, int((end_dt - start_dt).total_seconds() / 60))
                    name = (loc.get("name") or loc.get("address") or "Visited Place").strip()
                    events.append(
                        NormalizedEvent(
                            fingerprint=f"maps:visit:{start_dt.isoformat()}:{loc.get('placeId', name)}",
                            event_type=LifeEvent.EventType.PLACE_VISIT,
                            occurred_at=start_dt,
                            title=name[:255],
                            summary=f"Spent {mins} mins at {loc.get('address') or name}",
                            duration_seconds=mins * 60,
                            numeric_value=Decimal(str(mins)),
                            unit="mins",
                            tags=["maps", "place"],
                            metadata={"place_id": loc.get("placeId", ""), "address": loc.get("address", "")},
                            raw_payload=pv,
                        )
                    )
                elif "activitySegment" in obj:
                    seg = obj["activitySegment"]
                    dur = seg.get("duration") or {}
                    start_dt = _parse_iso(dur["startTimestamp"])
                    end_dt = _parse_iso(dur.get("endTimestamp", dur["startTimestamp"]))
                    mins = max(1, int((end_dt - start_dt).total_seconds() / 60))
                    dist_km = round(float(seg.get("distance") or 0) / 1000.0, 2)
                    act_type = str(seg.get("activityType") or "TRAVEL").replace("_", " ").title()
                    events.append(
                        NormalizedEvent(
                            fingerprint=f"maps:move:{start_dt.isoformat()}:{act_type}",
                            event_type=LifeEvent.EventType.PLACE_VISIT,
                            occurred_at=start_dt,
                            title=f"{act_type} ({dist_km} km)",
                            summary=f"Commute/travel segment: {dist_km} km in {mins} mins",
                            duration_seconds=mins * 60,
                            numeric_value=Decimal(str(dist_km)),
                            unit="km",
                            tags=["maps", "commute"],
                            metadata={"activity_type": act_type, "distance_km": dist_km},
                            raw_payload=seg,
                        )
                    )
            except Exception as exc:
                errors.append(f"Maps timelineObject #{idx}: {exc}")

        # Format B: Newer on-device Timeline.json (`semanticSegments`)
        for idx, seg in enumerate(data.get("semanticSegments") or []):
            try:
                start_dt = _parse_iso(seg["startTime"])
                end_dt = _parse_iso(seg.get("endTime", seg["startTime"]))
                mins = max(1, int((end_dt - start_dt).total_seconds() / 60))
                if "visit" in seg:
                    cand = (seg["visit"].get("topCandidate") or {})
                    pid = cand.get("placeId") or cand.get("semanticType") or "Place"
                    label = str(cand.get("semanticType") or "Visited Place").replace("_", " ").title()
                    events.append(
                        NormalizedEvent(
                            fingerprint=f"maps:seg_visit:{start_dt.isoformat()}:{pid}",
                            event_type=LifeEvent.EventType.PLACE_VISIT,
                            occurred_at=start_dt,
                            title=label[:255],
                            summary=f"Visited {label} for {mins} mins",
                            duration_seconds=mins * 60,
                            numeric_value=Decimal(str(mins)),
                            unit="mins",
                            tags=["maps", "place"],
                            metadata={"place_id": pid},
                            raw_payload=seg,
                        )
                    )
                elif "activity" in seg:
                    act = seg["activity"]
                    dist_km = round(float(act.get("distanceMeters") or 0) / 1000.0, 2)
                    act_type = str((act.get("topCandidate") or {}).get("type") or "Travel").replace("_", " ").title()
                    events.append(
                        NormalizedEvent(
                            fingerprint=f"maps:seg_act:{start_dt.isoformat()}:{act_type}",
                            event_type=LifeEvent.EventType.PLACE_VISIT,
                            occurred_at=start_dt,
                            title=f"{act_type} ({dist_km} km)",
                            summary=f"{dist_km} km in {mins} mins",
                            duration_seconds=mins * 60,
                            numeric_value=Decimal(str(dist_km)),
                            unit="km",
                            tags=["maps", "commute"],
                            metadata={"activity_type": act_type, "distance_km": dist_km},
                            raw_payload=seg,
                        )
                    )
            except Exception as exc:
                errors.append(f"Maps semanticSegment #{idx}: {exc}")

        return events, errors

"""Services for aggregating LifeEvents into fast DailySnapshot rows."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Iterable

from django.db.models import Count, Q, Sum

from .models import DailySnapshot, LifeEvent


def rebuild_daily_snapshots(
    owner,
    days: Iterable[date] | None = None,
) -> int:
    """Recompute DailySnapshot rows for the given days (or all days with events).

    Uses SQL aggregations so even thousands of events roll up in milliseconds.
    Returns the number of snapshot rows created or updated.
    """
    qs = LifeEvent.objects.filter(owner=owner)
    target_days = sorted(set(days)) if days is not None else None
    if target_days is not None:
        if not target_days:
            return 0
        qs = qs.filter(local_date__in=target_days)

    rows = (
        qs.values("local_date")
        .annotate(
            sleep_hours=Sum("numeric_value", filter=Q(event_type=LifeEvent.EventType.SLEEP)),
            total_spend=Sum("numeric_value", filter=Q(event_type=LifeEvent.EventType.EXPENSE)),
            meeting_count=Count("id", filter=Q(event_type=LifeEvent.EventType.MEETING)),
            meeting_seconds=Sum("duration_seconds", filter=Q(event_type=LifeEvent.EventType.MEETING)),
            commit_count=Count("id", filter=Q(event_type=LifeEvent.EventType.COMMIT)),
            tracks_played=Count("id", filter=Q(event_type=LifeEvent.EventType.TRACK_PLAYED)),
            late_browse_seconds=Sum(
                "duration_seconds",
                filter=Q(event_type=LifeEvent.EventType.PAGE_VISIT, metadata__is_late_night=True),
            ),
        )
        .order_by("local_date")
    )

    # Separate query for M2M tag filter so Sum("numeric_value") never double-counts joined rows!
    food_delivery_by_day = {
        entry["local_date"]: entry["amount"] or Decimal("0.00")
        for entry in (
            qs.filter(
                event_type=LifeEvent.EventType.EXPENSE,
                tags__slug="food-delivery",
            )
            .values("local_date")
            .annotate(amount=Sum("numeric_value"))
        )
    }

    updated = 0
    for row in rows:
        day = row["local_date"]
        sleep_val = float(row["sleep_hours"]) if row["sleep_hours"] is not None else None
        meeting_secs = row["meeting_seconds"] or 0
        late_secs = row["late_browse_seconds"] or 0

        DailySnapshot.objects.update_or_create(
            owner=owner,
            day=day,
            defaults={
                "sleep_hours": round(sleep_val, 2) if sleep_val is not None else None,
                "total_spend": row["total_spend"] or Decimal("0.00"),
                "food_delivery_spend": food_delivery_by_day.get(day, Decimal("0.00")),
                "meeting_count": row["meeting_count"] or 0,
                "meeting_hours": round(meeting_secs / 3600.0, 2),
                "commit_count": row["commit_count"] or 0,
                "tracks_played": row["tracks_played"] or 0,
                "late_night_browse_mins": int(round(late_secs / 60.0)),
            },
        )
        updated += 1

    return updated

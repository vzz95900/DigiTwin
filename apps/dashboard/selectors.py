"""Database selectors and KPI computations for the DigiTwin dashboard.

Keeping query logic here (instead of inside views) makes views thin,
prevents N+1 queries, and lets us unit-test metrics cleanly.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pandas as pd
from django.contrib.auth import get_user_model
from django.db.models import Avg, Count, Max, Q, Sum

from apps.connectors.models import DataSource, IngestionRun
from apps.timeline.models import DailySnapshot, LifeEvent

User = get_user_model()


def get_active_owner(request):
    """Return the authenticated user, or fall back to the seeded demo user in dev mode."""
    if request.user.is_authenticated:
        return request.user
    return User.objects.filter(username="demo").first() or User.objects.first()


def get_snapshots_df(owner, days: int | None = 90) -> pd.DataFrame:
    """Load DailySnapshot rows into a sorted Pandas DataFrame with lag columns."""
    qs = DailySnapshot.objects.filter(owner=owner).order_by("day")
    if days is not None:
        latest = qs.aggregate(max_day=Max("day"))["max_day"]
        if latest:
            cutoff = latest - timedelta(days=days - 1)
            qs = qs.filter(day__gte=cutoff)

    records = list(
        qs.values(
            "day",
            "sleep_hours",
            "total_spend",
            "food_delivery_spend",
            "meeting_count",
            "meeting_hours",
            "commit_count",
            "tracks_played",
            "late_night_browse_mins",
        )
    )
    if not records:
        return pd.DataFrame()

    df = pd.DataFrame(records)
    df["day"] = pd.to_datetime(df["day"])
    for col in ("total_spend", "food_delivery_spend"):
        df[col] = df[col].astype(float)
    df["other_spend"] = (df["total_spend"] - df["food_delivery_spend"]).clip(lower=0.0)
    df["spend_7d_avg"] = df["total_spend"].rolling(window=7, min_periods=1).mean()
    # Lag column: previous night's browsing vs today's sleep
    df["prev_late_browse_mins"] = df["late_night_browse_mins"].shift(1)
    return df


def _pct_delta(current: float, previous: float) -> float | None:
    if previous == 0:
        return None
    return round(((current - previous) / previous) * 100.0, 1)


def compute_overview_kpis(owner, days: int | None = 90) -> dict:
    """Compute top-line KPIs and compare against the immediately preceding window."""
    qs = DailySnapshot.objects.filter(owner=owner)
    latest = qs.aggregate(max_day=Max("day"))["max_day"]
    if not latest:
        return {"has_data": False, "cards": [], "signal_callout": None}

    if days is not None:
        cur_start = latest - timedelta(days=days - 1)
        prev_end = cur_start - timedelta(days=1)
        prev_start = prev_end - timedelta(days=days - 1)
        cur_qs = qs.filter(day__gte=cur_start, day__lte=latest)
        prev_qs = qs.filter(day__gte=prev_start, day__lte=prev_end)
    else:
        cur_qs = qs
        prev_qs = qs.none()

    agg_spec = {
        "avg_sleep": Avg("sleep_hours"),
        "total_spend": Sum("total_spend"),
        "food_spend": Sum("food_delivery_spend"),
        "total_commits": Sum("commit_count"),
        "total_meeting_hrs": Sum("meeting_hours"),
        "avg_late_browse": Avg("late_night_browse_mins"),
    }
    cur = cur_qs.aggregate(**agg_spec)
    prev = prev_qs.aggregate(**agg_spec) if prev_qs.exists() else {}

    def _val(d, k, default=0.0):
        v = d.get(k)
        return float(v) if v is not None else default

    sleep_c, sleep_p = _val(cur, "avg_sleep"), _val(prev, "avg_sleep")
    spend_c, spend_p = _val(cur, "total_spend"), _val(prev, "total_spend")
    food_c, food_p = _val(cur, "food_spend"), _val(prev, "food_spend")
    comm_c, comm_p = _val(cur, "total_commits"), _val(prev, "total_commits")
    meet_c, meet_p = _val(cur, "total_meeting_hrs"), _val(prev, "total_meeting_hrs")

    cards = [
        {
            "label": "Avg Sleep",
            "value": f"{sleep_c:.1f} hrs",
            "delta": _pct_delta(sleep_c, sleep_p),
            "good_direction": "up",
            "sub": "per night",
        },
        {
            "label": "Total Spend",
            "value": f"₹{spend_c:,.0f}",
            "delta": _pct_delta(spend_c, spend_p),
            "good_direction": "down",
            "sub": f"{cur_qs.count()} days tracked",
        },
        {
            "label": "Food Delivery",
            "value": f"₹{food_c:,.0f}",
            "delta": _pct_delta(food_c, food_p),
            "good_direction": "down",
            "sub": f"{(food_c / spend_c * 100):.0f}% of total spend" if spend_c else "0% of spend",
        },
        {
            "label": "GitHub Commits",
            "value": f"{int(comm_c):,}",
            "delta": _pct_delta(comm_c, comm_p),
            "good_direction": "up",
            "sub": f"{comm_c / max(cur_qs.count(), 1):.1f} / day avg",
        },
        {
            "label": "Meeting Load",
            "value": f"{meet_c:.1f} hrs",
            "delta": _pct_delta(meet_c, meet_p),
            "good_direction": "down",
            "sub": f"{meet_c / max(cur_qs.count(), 1):.1f} hrs / day",
        },
    ]

    # Quick behavioral signal preview (precursor to Phase 4 Insight Engine!)
    stressed_avg = cur_qs.filter(sleep_hours__lt=6.2, meeting_count__gte=3).aggregate(
        avg=Avg("food_delivery_spend"), n=Count("id")
    )
    rested_avg = cur_qs.filter(sleep_hours__gte=7.0).aggregate(
        avg=Avg("food_delivery_spend"), n=Count("id")
    )
    signal_callout = None
    if stressed_avg["n"] >= 3 and rested_avg["n"] >= 3 and (rested_avg["avg"] or 0) > 0:
        s_val = float(stressed_avg["avg"] or 0)
        r_val = float(rested_avg["avg"] or 0)
        pct = ((s_val - r_val) / r_val) * 100.0
        signal_callout = {
            "headline": f"You spend {abs(pct):.0f}% {'more' if pct >= 0 else 'less'} on food delivery on low-sleep, heavy-meeting days.",
            "detail": (
                f"Stressed days (<6.2h sleep & 3+ meetings): ₹{s_val:.0f}/day avg (n={stressed_avg['n']}) "
                f"vs Rested days (≥7h sleep): ₹{r_val:.0f}/day avg (n={rested_avg['n']})."
            ),
        }

    return {
        "has_data": True,
        "days_count": cur_qs.count(),
        "date_range": f"{cur_qs.order_by('day').first().day:%b %d, %Y} — {latest:%b %d, %Y}",
        "cards": cards,
        "signal_callout": signal_callout,
    }


def get_filtered_events_queryset(owner, params):
    """Build an optimized LifeEvent queryset from GET query parameters."""
    qs = (
        LifeEvent.objects.filter(owner=owner)
        .select_related("source")
        .prefetch_related("tags")
        .order_by("-occurred_at")
    )

    q = (params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(summary__icontains=q))

    event_type = (params.get("type") or "").strip()
    if event_type:
        qs = qs.filter(event_type=event_type)

    source_id = (params.get("source") or "").strip()
    if source_id:
        qs = qs.filter(source_id=source_id)

    tag_slug = (params.get("tag") or "").strip()
    if tag_slug:
        qs = qs.filter(tags__slug=tag_slug)

    date_from = (params.get("from") or "").strip()
    if date_from:
        qs = qs.filter(local_date__gte=date_from)

    date_to = (params.get("to") or "").strip()
    if date_to:
        qs = qs.filter(local_date__lte=date_to)

    return qs.distinct()


def get_sources_overview(owner) -> list[DataSource]:
    return list(
        DataSource.objects.filter(owner=owner)
        .annotate(event_count=Count("events"), run_count=Count("ingestion_runs"))
        .order_by("name")
    )


def get_recent_runs(owner, limit: int = 20) -> list[IngestionRun]:
    return list(
        IngestionRun.objects.filter(source__owner=owner)
        .select_related("source")
        .order_by("-created_at")[:limit]
    )


def get_recent_activity(owner, limit: int = 7) -> list[LifeEvent]:
    return list(
        LifeEvent.objects.filter(owner=owner)
        .select_related("source")
        .prefetch_related("tags")
        .order_by("-occurred_at")[:limit]
    )

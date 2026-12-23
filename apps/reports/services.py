"""Weekly Briefing & Roast report generator grounded in real DailySnapshot deltas."""
from __future__ import annotations

from datetime import date, timedelta

from django.db.models import Avg, Max, Sum
from django.utils import timezone

from apps.insights.models import Insight
from apps.timeline.models import DailySnapshot

from .models import WeeklyReport


def _pct_delta(cur: float, prev: float) -> float | None:
    if prev == 0:
        return None
    return round(((cur - prev) / prev) * 100.0, 1)


def _window_stats(qs) -> dict:
    agg = qs.aggregate(
        avg_sleep=Avg("sleep_hours"),
        total_spend=Sum("total_spend"),
        food_spend=Sum("food_delivery_spend"),
        commits=Sum("commit_count"),
        meeting_hrs=Sum("meeting_hours"),
        late_browse_mins=Sum("late_night_browse_mins"),
    )
    return {
        "days": qs.count(),
        "avg_sleep": round(float(agg["avg_sleep"] or 0.0), 2),
        "total_spend": round(float(agg["total_spend"] or 0.0), 2),
        "food_spend": round(float(agg["food_spend"] or 0.0), 2),
        "commits": int(agg["commits"] or 0),
        "meeting_hrs": round(float(agg["meeting_hrs"] or 0.0), 1),
        "late_browse_mins": int(agg["late_browse_mins"] or 0),
    }


def _render_briefing(week_start: date, week_end: date, cur: dict, deltas: dict, best_day: dict | None, chaotic_day: dict | None, top_insight: str) -> str:
    lines = [
        f"Week of {week_start:%b %d} – {week_end:%b %d, %Y} ({cur['days']} days tracked)",
        "",
        f"• Sleep: {cur['avg_sleep']:.1f} hrs/night" + (f" ({deltas['avg_sleep']:+.1f}% vs prior week)" if deltas["avg_sleep"] is not None else ""),
        f"• Spending: ₹{cur['total_spend']:,.0f} total, including ₹{cur['food_spend']:,.0f} on food delivery" + (f" ({deltas['food_spend']:+.1f}% WoW)" if deltas["food_spend"] is not None else ""),
        f"• Output: {cur['commits']} GitHub commits against {cur['meeting_hrs']:.1f} meeting hours.",
        f"• Late-night browsing: {cur['late_browse_mins']} mins total.",
    ]
    if best_day:
        lines.append(f"• Best day: {best_day['day']} ({best_day['commits']} commits, {best_day['sleep']}h sleep).")
    if chaotic_day:
        lines.append(f"• Most chaotic day: {chaotic_day['day']} ({chaotic_day['meetings']} meetings, {chaotic_day['sleep']}h sleep, ₹{chaotic_day['food']:.0f} food delivery).")
    if top_insight:
        lines.append(f"\nStrongest active pattern: {top_insight}")
    return "\n".join(lines)


def _render_roast(week_start: date, week_end: date, cur: dict, deltas: dict, best_day: dict | None, chaotic_day: dict | None, top_insight: str) -> str:
    jabs = [f"Weekly Reality Check ({week_start:%b %d} – {week_end:%b %d}):"]

    if cur["avg_sleep"] < 6.4:
        jabs.append(
            f"You averaged {cur['avg_sleep']:.1f} hours of sleep — bold strategy treating insomnia like a productivity hack."
        )
    else:
        jabs.append(f"Credit where it's due: {cur['avg_sleep']:.1f}h avg sleep means you almost acted like a functional adult.")

    if cur["food_spend"] > 0:
        share = (cur["food_spend"] / max(cur["total_spend"], 1.0)) * 100.0
        jabs.append(
            f"Food delivery hit ₹{cur['food_spend']:,.0f} ({share:.0f}% of your weekly spend). Your kitchen called; it misses you."
        )

    if cur["late_browse_mins"] >= 180:
        jabs.append(
            f"You burned {cur['late_browse_mins']} minutes doomscrolling past 11 PM. That's a full feature film of bad decisions."
        )

    if chaotic_day:
        jabs.append(
            f"Hall of Shame MVP: {chaotic_day['day']} — {chaotic_day['meetings']} meetings, {chaotic_day['sleep']}h sleep, "
            f"and ₹{chaotic_day['food']:.0f} in stress-ordered takeout."
        )
    if best_day:
        jabs.append(
            f"At least on {best_day['day']} you remembered how to ship ({best_day['commits']} commits on {best_day['sleep']}h sleep)."
        )
    if top_insight:
        jabs.append(f"Receipts from your own data: {top_insight}")
    return "\n\n".join(jabs)


def generate_weekly_report(owner, week_start: date | None = None) -> WeeklyReport:
    """Compile a WeeklyReport for the given Monday week_start (defaults to latest 7 days)."""
    all_snaps = DailySnapshot.objects.filter(owner=owner)
    latest_day = all_snaps.aggregate(max_day=Max("day"))["max_day"]
    if not latest_day:
        raise ValueError("No DailySnapshot data available yet to generate a report.")

    if week_start is None:
        week_end = latest_day
        week_start = week_end - timedelta(days=6)
    else:
        week_end = week_start + timedelta(days=6)

    prev_end = week_start - timedelta(days=1)
    prev_start = prev_end - timedelta(days=6)

    cur_qs = all_snaps.filter(day__gte=week_start, day__lte=week_end).order_by("day")
    prev_qs = all_snaps.filter(day__gte=prev_start, day__lte=prev_end)

    cur = _window_stats(cur_qs)
    prev = _window_stats(prev_qs)
    deltas = {
        k: _pct_delta(cur[k], prev[k])
        for k in ("avg_sleep", "total_spend", "food_spend", "commits", "meeting_hrs", "late_browse_mins")
    }

    snaps = list(cur_qs)
    best_day = None
    chaotic_day = None
    if snaps:
        best = max(snaps, key=lambda s: s.commit_count * 2 + (s.sleep_hours or 0) - s.meeting_count)
        best_day = {
            "day": best.day.isoformat(),
            "commits": best.commit_count,
            "sleep": best.sleep_hours or 0,
            "meetings": best.meeting_count,
        }
        chaos = max(
            snaps,
            key=lambda s: (s.meeting_count * 2.0) + max(0.0, 7.0 - (s.sleep_hours or 7.0)) * 2.5 + float(s.food_delivery_spend) / 250.0,
        )
        chaotic_day = {
            "day": chaos.day.isoformat(),
            "meetings": chaos.meeting_count,
            "sleep": chaos.sleep_hours or 0,
            "food": float(chaos.food_delivery_spend),
        }

    top_ins = (
        Insight.objects.filter(owner=owner)
        .exclude(status=Insight.Status.DISMISSED)
        .order_by("-effect_size")
        .first()
    )
    top_insight_text = top_ins.headline if top_ins else ""

    briefing = _render_briefing(week_start, week_end, cur, deltas, best_day, chaotic_day, top_insight_text)
    roast = _render_roast(week_start, week_end, cur, deltas, best_day, chaotic_day, top_insight_text)

    payload = {
        "current": cur,
        "previous": prev,
        "deltas": deltas,
        "best_day": best_day,
        "chaotic_day": chaotic_day,
        "top_insight": top_insight_text,
    }

    report, _ = WeeklyReport.objects.update_or_create(
        owner=owner,
        week_start=week_start,
        defaults={
            "week_end": week_end,
            "metrics_payload": payload,
            "briefing_text": briefing,
            "roast_text": roast,
            "provider_used": "local-template",
            "generated_at": timezone.now(),
        },
    )
    return report

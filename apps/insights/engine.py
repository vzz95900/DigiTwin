"""Deterministic statistical correlation & anomaly engine (Pandas + SciPy).

Core principle: calculate real math first (Pearson r, p-value, sample size,
threshold deltas, rolling z-scores) so every surfaced insight is verifiable.
"""
from __future__ import annotations

import itertools
import json
from datetime import timedelta

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from django.db.models import Max
from django.utils import timezone
from scipy import stats

from apps.timeline.models import DailySnapshot

from .models import Insight

METRIC_LABELS: dict[str, str] = {
    "sleep_hours": "Sleep Hours",
    "total_spend": "Total Spend (₹)",
    "food_delivery_spend": "Food Delivery (₹)",
    "meeting_count": "Meeting Count",
    "meeting_hours": "Meeting Hours",
    "commit_count": "GitHub Commits",
    "tracks_played": "Tracks Played",
    "late_night_browse_mins": "Late-Night Browsing (m)",
}

# Skip obvious mathematical tautologies so insights remain genuinely surprising
SKIP_PAIRS: set[frozenset[str]] = {
    frozenset(("total_spend", "food_delivery_spend")),
    frozenset(("meeting_count", "meeting_hours")),
}

SHORT_LABELS: dict[str, str] = {
    "sleep_hours": "Sleep",
    "total_spend": "Spend",
    "food_delivery_spend": "Food Deliv.",
    "meeting_count": "Meetings",
    "meeting_hours": "Meet Hrs",
    "commit_count": "Commits",
    "tracks_played": "Tracks",
    "late_night_browse_mins": "Late Browse",
}


def load_snapshot_dataframe(owner, days: int | None = None) -> pd.DataFrame:
    qs = DailySnapshot.objects.filter(owner=owner).order_by("day")
    if days is not None:
        latest = qs.aggregate(max_day=Max("day"))["max_day"]
        if latest:
            qs = qs.filter(day__gte=latest - timedelta(days=days - 1))

    rows = list(qs.values("day", *METRIC_LABELS.keys()))
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    df["day"] = pd.to_datetime(df["day"])
    for col in METRIC_LABELS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def _classify_r(abs_r: float) -> str:
    if abs_r >= 0.55:
        return Insight.Strength.STRONG
    if abs_r >= 0.35:
        return Insight.Strength.MODERATE
    return Insight.Strength.NOTABLE


def _upsert_insight(owner, *, fingerprint: str, now, defaults: dict) -> tuple[Insight, bool]:
    """Create or update an insight while preserving user bookmarked/dismissed status."""
    existing = Insight.objects.filter(owner=owner, fingerprint=fingerprint).first()
    if existing:
        for k, v in defaults.items():
            setattr(existing, k, v)
        existing.computed_at = now
        existing.save()
        return existing, False
    obj = Insight.objects.create(
        owner=owner,
        fingerprint=fingerprint,
        computed_at=now,
        **defaults,
    )
    return obj, True


def compute_insights(
    owner,
    *,
    days: int | None = None,
    min_samples: int = 14,
    max_anomalies: int = 12,
) -> dict[str, int]:
    """Run correlations (lag 0 & 1), threshold comparisons, and z-score anomaly checks."""
    df = load_snapshot_dataframe(owner, days=days)
    if df.empty or len(df) < min_samples:
        return {"created": 0, "updated": 0, "correlations": 0, "thresholds": 0, "anomalies": 0}

    now = timezone.now()
    stats_out = {"created": 0, "updated": 0, "correlations": 0, "thresholds": 0, "anomalies": 0}
    metrics = list(METRIC_LABELS.keys())

    # 1. Same-day (lag=0) & Next-day (lag=1) Pearson correlations
    for a, b in itertools.combinations(metrics, 2):
        if frozenset((a, b)) in SKIP_PAIRS:
            continue

        # Lag 0
        pair = df[[a, b]].dropna()
        if len(pair) >= min_samples and pair[a].nunique() >= 3 and pair[b].nunique() >= 3:
            r, p = stats.pearsonr(pair[a], pair[b])
            if np.isfinite(r) and abs(r) >= 0.25 and p < 0.05:
                direction = "moves up with" if r > 0 else "drops as"
                qualifier = "increases" if r < 0 else "increases"
                headline = (
                    f"{SHORT_LABELS[b]} {direction} {SHORT_LABELS[a]}"
                    if r > 0
                    else f"{SHORT_LABELS[b]} drops when {SHORT_LABELS[a]} rises"
                )
                _, created = _upsert_insight(
                    owner,
                    fingerprint=f"corr:{a}:{b}:lag0",
                    now=now,
                    defaults={
                        "insight_type": Insight.InsightType.CORRELATION,
                        "strength": _classify_r(abs(r)),
                        "metric_a": a,
                        "metric_b": b,
                        "lag_days": 0,
                        "correlation_r": round(float(r), 3),
                        "p_value": round(float(p), 5),
                        "effect_size": round(abs(float(r)), 3),
                        "sample_size": int(len(pair)),
                        "headline": headline,
                        "explanation": (
                            f"Same-day Pearson r = {r:+.3f} (p = {p:.4f}, n = {len(pair)} days). "
                            f"Higher {METRIC_LABELS[a].lower()} tends to coincide with "
                            f"{'higher' if r > 0 else 'lower'} {METRIC_LABELS[b].lower()}."
                        ),
                    },
                )
                stats_out["created" if created else "updated"] += 1
                stats_out["correlations"] += 1

    # Targeted lag-1 causal hypotheses (yesterday's behavior -> today's outcome)
    lag_pairs = [
        ("late_night_browse_mins", "sleep_hours"),
        ("late_night_browse_mins", "commit_count"),
        ("sleep_hours", "commit_count"),
        ("meeting_hours", "sleep_hours"),
        ("sleep_hours", "food_delivery_spend"),
    ]
    for a, b in lag_pairs:
        lag_df = pd.DataFrame({"a_prev": df[a].shift(1), "b_cur": df[b]}).dropna()
        if len(lag_df) >= min_samples and lag_df["a_prev"].nunique() >= 3 and lag_df["b_cur"].nunique() >= 3:
            r, p = stats.pearsonr(lag_df["a_prev"], lag_df["b_cur"])
            if np.isfinite(r) and abs(r) >= 0.25 and p < 0.05:
                headline = (
                    f"Prior-day {SHORT_LABELS[a]} predicts next-day {SHORT_LABELS[b]}"
                )
                _, created = _upsert_insight(
                    owner,
                    fingerprint=f"corr:{a}:{b}:lag1",
                    now=now,
                    defaults={
                        "insight_type": Insight.InsightType.CORRELATION,
                        "strength": _classify_r(abs(r)),
                        "metric_a": a,
                        "metric_b": b,
                        "lag_days": 1,
                        "correlation_r": round(float(r), 3),
                        "p_value": round(float(p), 5),
                        "effect_size": round(abs(float(r)), 3),
                        "sample_size": int(len(lag_df)),
                        "headline": headline,
                        "explanation": (
                            f"Lag-1 Pearson r = {r:+.3f} (p = {p:.4f}, n = {len(lag_df)} pairs). "
                            f"When {METRIC_LABELS[a].lower()} rises on day T, "
                            f"{METRIC_LABELS[b].lower()} tends to move "
                            f"{'higher' if r > 0 else 'lower'} on day T+1."
                        ),
                    },
                )
                stats_out["created" if created else "updated"] += 1
                stats_out["correlations"] += 1

    # 2. Human-readable Threshold Comparisons
    df_lag = df.copy()
    df_lag["prev_late_browse"] = df_lag["late_night_browse_mins"].shift(1)
    threshold_rules = [
        (
            "thr:low_sleep:food_delivery",
            df_lag["sleep_hours"] < 6.2,
            df_lag["sleep_hours"] >= 7.0,
            "sleep_hours",
            "food_delivery_spend",
            0,
            "Low-sleep days (<6.2h)",
            "Rested days (≥7h)",
            "₹",
        ),
        (
            "thr:heavy_meetings:commits",
            df_lag["meeting_count"] >= 4,
            df_lag["meeting_count"] <= 1,
            "meeting_count",
            "commit_count",
            0,
            "Heavy-meeting days (4+)",
            "Light-meeting days (≤1)",
            "",
        ),
        (
            "thr:heavy_meetings:food_delivery",
            df_lag["meeting_count"] >= 4,
            df_lag["meeting_count"] <= 1,
            "meeting_count",
            "food_delivery_spend",
            0,
            "Heavy-meeting days (4+)",
            "Light-meeting days (≤1)",
            "₹",
        ),
        (
            "thr:late_browse:next_sleep",
            df_lag["prev_late_browse"] > 45,
            df_lag["prev_late_browse"] <= 25,
            "late_night_browse_mins",
            "sleep_hours",
            1,
            "After >45m late browsing",
            "After ≤25m late browsing",
            " hrs",
        ),
    ]
    for fp, mask_hi, mask_lo, ma, mb, lag, lbl_hi, lbl_lo, unit in threshold_rules:
        g_hi = df_lag.loc[mask_hi, mb].dropna()
        g_lo = df_lag.loc[mask_lo, mb].dropna()
        if len(g_hi) < 5 or len(g_lo) < 5:
            continue
        mean_hi, mean_lo = float(g_hi.mean()), float(g_lo.mean())
        if mean_lo == 0:
            continue
        pct = ((mean_hi - mean_lo) / abs(mean_lo)) * 100.0
        if abs(pct) < 12.0:
            continue
        t_stat, p_val = stats.ttest_ind(g_hi, g_lo, equal_var=False)
        strength = (
            Insight.Strength.STRONG
            if abs(pct) >= 35.0
            else (Insight.Strength.MODERATE if abs(pct) >= 20.0 else Insight.Strength.NOTABLE)
        )
        prefix = "₹" if unit == "₹" else ""
        suffix = "" if unit == "₹" else unit
        _, created = _upsert_insight(
            owner,
            fingerprint=fp,
            now=now,
            defaults={
                "insight_type": Insight.InsightType.THRESHOLD,
                "strength": strength,
                "metric_a": ma,
                "metric_b": mb,
                "lag_days": lag,
                "correlation_r": None,
                "p_value": round(float(p_val), 5) if np.isfinite(p_val) else None,
                "effect_size": round(float(pct), 1),
                "sample_size": int(len(g_hi) + len(g_lo)),
                "headline": (
                    f"{SHORT_LABELS[mb]} is {abs(pct):.0f}% "
                    f"{'higher' if pct > 0 else 'lower'} — {lbl_hi.lower()}"
                ),
                "explanation": (
                    f"{lbl_hi}: {prefix}{mean_hi:.1f}{suffix} avg (n={len(g_hi)}) vs "
                    f"{lbl_lo}: {prefix}{mean_lo:.1f}{suffix} avg (n={len(g_lo)}). "
                    f"Welch's t-test p = {p_val:.4f}."
                ),
            },
        )
        stats_out["created" if created else "updated"] += 1
        stats_out["thresholds"] += 1

    # 3. Rolling 21-day Z-Score Anomaly Detection
    anomaly_candidates: list[tuple[float, dict]] = []
    anomaly_metrics = ["total_spend", "food_delivery_spend", "sleep_hours", "commit_count", "late_night_browse_mins"]
    for col in anomaly_metrics:
        s = df[col]
        rolling_mean = s.shift(1).rolling(window=21, min_periods=10).mean()
        rolling_std = s.shift(1).rolling(window=21, min_periods=10).std()
        z_scores = (s - rolling_mean) / rolling_std.replace(0, np.nan)
        for idx, z in z_scores.items():
            if not np.isfinite(z) or abs(z) < 2.2:
                continue
            val = float(s.loc[idx])
            base = float(rolling_mean.loc[idx])
            day_val = df.loc[idx, "day"].date()
            direction = "spike" if z > 0 else "drop"
            anomaly_candidates.append(
                (
                    abs(float(z)),
                    {
                        "fp": f"anom:{col}:{day_val.isoformat()}",
                        "defaults": {
                            "insight_type": Insight.InsightType.ANOMALY,
                            "strength": Insight.Strength.STRONG if abs(z) >= 3.0 else Insight.Strength.MODERATE,
                            "metric_a": col,
                            "metric_b": "",
                            "lag_days": 0,
                            "correlation_r": None,
                            "p_value": None,
                            "effect_size": round(float(z), 2),
                            "sample_size": 21,
                            "anomaly_date": day_val,
                            "headline": f"Unusual {SHORT_LABELS[col]} {direction} on {day_val:%b %d} (z={z:+.1f})",
                            "explanation": (
                                f"Recorded {val:.1f} vs prior 21-day rolling baseline of {base:.1f} "
                                f"({abs(z):.1f} standard deviations {'above' if z > 0 else 'below'} normal)."
                            ),
                        },
                    },
                )
            )

    anomaly_candidates.sort(key=lambda item: item[0], reverse=True)
    for _, payload in anomaly_candidates[:max_anomalies]:
        _, created = _upsert_insight(owner, fingerprint=payload["fp"], now=now, defaults=payload["defaults"])
        stats_out["created" if created else "updated"] += 1
        stats_out["anomalies"] += 1

    return stats_out


def build_correlation_heatmap_json(owner, days: int | None = None) -> str | None:
    """Build a monochrome grayish-black Plotly correlation heatmap JSON."""
    df = load_snapshot_dataframe(owner, days=days)
    if df.empty or len(df) < 7:
        return None

    cols = list(METRIC_LABELS.keys())
    corr = df[cols].corr(method="pearson").fillna(0.0).round(2)
    labels = [SHORT_LABELS[c] for c in cols]

    fig = go.Figure(
        data=go.Heatmap(
            z=corr.values.tolist(),
            x=labels,
            y=labels,
            zmin=-1,
            zmax=1,
            colorscale=[
                [0.0, "#e09a9a"],  # strong negative (soft muted rose)
                [0.5, "#1f1f24"],  # neutral charcoal
                [1.0, "#e6e6eb"],  # strong positive (clean silver-white)
            ],
            text=[[f"{v:+.2f}" for v in row] for row in corr.values],
            texttemplate="%{text}",
            textfont=dict(size=11),
            hovertemplate="<b>%{y}</b> × <b>%{x}</b><br>r = %{z:+.2f}<extra></extra>",
            colorbar=dict(title="r", thickness=12, len=0.85),
        )
    )
    fig.update_layout(
        height=390,
        margin=dict(l=90, r=24, t=16, b=72),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color="#c4c4ce", family="Inter, system-ui, sans-serif", size=12),
        xaxis=dict(tickangle=-30),
        hoverlabel=dict(bgcolor="#17171a", bordercolor="#40404a", font=dict(color="#f0f0f3")),
    )
    return json.dumps(fig.to_plotly_json(), default=str)

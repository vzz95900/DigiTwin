"""Server-side Plotly chart builders styled for the DigiTwin grayish-black theme.

Charts are serialized to lightweight JSON (data + layout) and hydrated in the
browser by Plotly.js so pages stay fast and clean.
"""
from __future__ import annotations

import json

import pandas as pd
import plotly.graph_objects as go
from scipy import stats

PALETTE = {
    "bg": "rgba(0,0,0,0)",
    "paper": "rgba(0,0,0,0)",
    "grid": "rgba(255,255,255,0.07)",
    "text": "#c4c4ce",
    "light": "#e6e6eb",
    "mid": "#8c8c96",
    "dark": "#52525b",
    "sage": "#9fd3b0",
    "sand": "#e0c488",
    "rose": "#e09a9a",
}


def _apply_dark_layout(fig: go.Figure, *, xaxis_title: str = "", yaxis_title: str = "", height: int = 320) -> str:
    fig.update_layout(
        height=height,
        margin=dict(l=48, r=20, t=18, b=46),
        paper_bgcolor=PALETTE["paper"],
        plot_bgcolor=PALETTE["bg"],
        font=dict(color=PALETTE["text"], family="Inter, system-ui, sans-serif", size=12),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1, font=dict(size=11)),
        xaxis=dict(title=xaxis_title, gridcolor=PALETTE["grid"], zeroline=False),
        yaxis=dict(title=yaxis_title, gridcolor=PALETTE["grid"], zeroline=False),
        hoverlabel=dict(bgcolor="#17171a", bordercolor="#40404a", font=dict(color="#f0f0f3")),
    )
    return json.dumps(fig.to_plotly_json(), default=str)


def _trendline(x_series: pd.Series, y_series: pd.Series) -> tuple[list[float], list[float], float] | None:
    pair = pd.DataFrame({"x": x_series, "y": y_series}).dropna()
    if len(pair) < 5 or pair["x"].nunique() < 2:
        return None
    res = stats.linregress(pair["x"], pair["y"])
    x_min, x_max = float(pair["x"].min()), float(pair["x"].max())
    xs = [x_min, x_max]
    ys = [res.intercept + res.slope * x for x in xs]
    return xs, ys, round(float(res.rvalue), 2)


def build_overview_charts(df: pd.DataFrame) -> dict[str, dict]:
    """Return chart payloads (title, subtitle, json) for the Overview page."""
    if df.empty:
        return {}

    days_str = df["day"].dt.strftime("%Y-%m-%d").tolist()

    # 1. Daily Spend Stacked Bar + 7-day Rolling Average
    fig_spend = go.Figure()
    fig_spend.add_trace(
        go.Bar(
            x=days_str,
            y=df["food_delivery_spend"].tolist(),
            name="Food Delivery",
            marker_color=PALETTE["light"],
        )
    )
    fig_spend.add_trace(
        go.Bar(
            x=days_str,
            y=df["other_spend"].tolist(),
            name="Other Spend",
            marker_color=PALETTE["dark"],
            opacity=0.9,
        )
    )
    fig_spend.add_trace(
        go.Scatter(
            x=days_str,
            y=df["spend_7d_avg"].round(2).tolist(),
            name="7d Avg",
            mode="lines",
            line=dict(color=PALETTE["sand"], width=2),
        )
    )
    fig_spend.update_layout(barmode="stack")

    # 2. Sleep vs. Food Delivery Spend (Scatter + Trendline + Meeting Load gray-to-white scale)
    sleep_food = df.dropna(subset=["sleep_hours"])
    fig_sf = go.Figure()
    fig_sf.add_trace(
        go.Scatter(
            x=sleep_food["sleep_hours"].tolist(),
            y=sleep_food["food_delivery_spend"].tolist(),
            mode="markers",
            name="Day",
            marker=dict(
                size=9,
                color=sleep_food["meeting_count"].tolist(),
                colorscale=[[0.0, "#3f3f46"], [0.5, "#9a9aa6"], [1.0, "#f4f4f6"]],
                line=dict(color="#17171a", width=1),
                showscale=True,
                colorbar=dict(title="Meetings", thickness=10, len=0.75),
                opacity=0.9,
            ),
            text=sleep_food["day"].dt.strftime("%b %d").tolist(),
            hovertemplate="<b>%{text}</b><br>Sleep: %{x:.1f}h<br>Food Delivery: ₹%{y:.0f}<extra></extra>",
        )
    )
    sf_trend = _trendline(sleep_food["sleep_hours"], sleep_food["food_delivery_spend"])
    sf_r = None
    if sf_trend:
        xs, ys, sf_r = sf_trend
        fig_sf.add_trace(
            go.Scatter(
                x=xs,
                y=ys,
                mode="lines",
                name=f"Trend (r={sf_r:+.2f})",
                line=dict(color=PALETTE["rose"], width=2, dash="dash"),
            )
        )

    # 3. Deep Work Balance: Commits vs Meeting Hours
    fig_work = go.Figure()
    fig_work.add_trace(
        go.Bar(
            x=days_str,
            y=df["commit_count"].tolist(),
            name="GitHub Commits",
            marker_color=PALETTE["mid"],
            opacity=0.85,
        )
    )
    fig_work.add_trace(
        go.Scatter(
            x=days_str,
            y=df["meeting_hours"].tolist(),
            name="Meeting Hours",
            mode="lines",
            line=dict(color=PALETTE["light"], width=2),
            yaxis="y2",
        )
    )
    fig_work.update_layout(
        yaxis2=dict(
            title="Meeting hrs",
            overlaying="y",
            side="right",
            showgrid=False,
            color=PALETTE["light"],
        )
    )

    # 4. Lag-1: Previous Night's Late Browsing -> Next Day's Sleep
    lag_df = df.dropna(subset=["prev_late_browse_mins", "sleep_hours"])
    fig_lag = go.Figure()
    fig_lag.add_trace(
        go.Scatter(
            x=lag_df["prev_late_browse_mins"].tolist(),
            y=lag_df["sleep_hours"].tolist(),
            mode="markers",
            name="Night → Morning",
            marker=dict(size=8, color=PALETTE["mid"], line=dict(color="#17171a", width=0.8), opacity=0.85),
            text=lag_df["day"].dt.strftime("%b %d").tolist(),
            hovertemplate="<b>%{text}</b><br>Prev Night Browse: %{x:.0f}m<br>Sleep: %{y:.1f}h<extra></extra>",
        )
    )
    lag_trend = _trendline(lag_df["prev_late_browse_mins"], lag_df["sleep_hours"])
    lag_r = None
    if lag_trend:
        xs, ys, lag_r = lag_trend
        fig_lag.add_trace(
            go.Scatter(
                x=xs,
                y=ys,
                mode="lines",
                name=f"Trend (r={lag_r:+.2f})",
                line=dict(color=PALETTE["sage"], width=2, dash="dash"),
            )
        )

    return {
        "spend_timeline": {
            "id": "chart-spend-timeline",
            "title": "Daily Spending Breakdown",
            "subtitle": "Food delivery vs. other expenses with 7-day rolling average",
            "json": _apply_dark_layout(fig_spend, yaxis_title="INR (₹)"),
        },
        "sleep_vs_food": {
            "id": "chart-sleep-food",
            "title": "Sleep vs. Food Delivery Spend",
            "subtitle": f"Colored by meeting count{f' · Pearson r = {sf_r:+.2f}' if sf_r is not None else ''}",
            "json": _apply_dark_layout(fig_sf, xaxis_title="Sleep Hours", yaxis_title="Food Delivery (₹)"),
        },
        "work_balance": {
            "id": "chart-work-balance",
            "title": "Deep Work Balance",
            "subtitle": "Daily GitHub commits plotted against calendar meeting hours",
            "json": _apply_dark_layout(fig_work, yaxis_title="Commits"),
        },
        "browse_sleep_lag": {
            "id": "chart-browse-sleep-lag",
            "title": "Late-Night Browsing → Next-Day Sleep",
            "subtitle": f"Lag-1 day analysis{f' · Pearson r = {lag_r:+.2f}' if lag_r is not None else ''}",
            "json": _apply_dark_layout(fig_lag, xaxis_title="Previous Night Browsing (mins)", yaxis_title="Sleep Hours"),
        },
    }

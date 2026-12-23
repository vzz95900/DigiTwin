"""Pluggable LLM synthesis layer for DigiTwin 'Ask My Twin' RAG.

Supported DIGITWIN_LLM_PROVIDER values:
- none   : 100% offline, deterministic, data-grounded synthesizer (default)
- gemini : Google Gemini REST API (requires GEMINI_API_KEY)
- ollama : Local Ollama server (uses OLLAMA_BASE_URL and OLLAMA_MODEL)

If a configured external provider errors or times out, automatically falls back
to the grounded local synthesizer so Q&A never breaks.
"""
from __future__ import annotations

import logging
import os

import requests
from django.conf import settings

logger = logging.getLogger(__name__)


def _build_context_block(retrieved, insights, stats: dict) -> str:
    lines = ["SUMMARY STATS:"]
    if stats:
        lines.append(
            f"- Days tracked: {stats.get('days')} | Avg sleep: {stats.get('avg_sleep')}h | "
            f"Total spend: ₹{stats.get('total_spend')} | Food delivery: ₹{stats.get('food_delivery_spend')} | "
            f"Commits: {stats.get('total_commits')}"
        )
        if stats.get("peak_food_day"):
            lines.append(f"- Peak food delivery day: {stats['peak_food_day']['day']} (₹{stats['peak_food_day']['amount']})")
        if stats.get("lowest_sleep_day"):
            lines.append(f"- Lowest sleep day: {stats['lowest_sleep_day']['day']} ({stats['lowest_sleep_day']['hours']}h)")
        if stats.get("peak_commit_day"):
            lines.append(f"- Highest commit day: {stats['peak_commit_day']['day']} ({stats['peak_commit_day']['commits']} commits)")

    if insights:
        lines.append("\nVERIFIED INSIGHTS:")
        for ins in insights:
            lines.append(f"- {ins.headline} ({ins.explanation})")

    if retrieved:
        lines.append("\nTOP CITED LIFE EVENTS:")
        for idx, item in enumerate(retrieved, start=1):
            ev = item.event
            val = f"{ev.numeric_value} {ev.unit}" if ev.numeric_value is not None else ""
            lines.append(
                f"[{idx}] {ev.local_date} | {ev.event_type} | {ev.title} {val} | {ev.summary} (score={item.score:.2f})"
            )
    return "\n".join(lines)


def _call_gemini(question: str, context: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set.")
    model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    prompt = (
        "You are DigiTwin, a sharp, concise personal data analyst. "
        "Answer the user's question using ONLY the provided personal context. "
        "Cite specific dates and numbers when present. Never invent data.\n\n"
        f"{context}\n\nUSER QUESTION: {question}"
    )
    resp = requests.post(
        url,
        headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "thinkingConfig": {"thinkingBudget": 0},
                "maxOutputTokens": 500,
                "temperature": 0.3,
            },
        },
        timeout=25,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Gemini API HTTP {resp.status_code}")
    data = resp.json()
    parts = data["candidates"][0]["content"].get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
    if not text:
        raise RuntimeError("Gemini returned an empty response.")
    return text


def _call_ollama(question: str, context: str) -> str:
    base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    model = os.getenv("OLLAMA_MODEL", "llama3.1").strip()
    resp = requests.post(
        f"{base_url}/api/chat",
        json={
            "model": model,
            "stream": False,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are DigiTwin, a concise personal data analyst. "
                        "Use ONLY the provided data context and cite exact dates/numbers."
                    ),
                },
                {"role": "user", "content": f"{context}\n\nQUESTION: {question}"},
            ],
        },
        timeout=45,
    )
    resp.raise_for_status()
    return resp.json()["message"]["content"].strip()


def _synthesize_local(question: str, retrieved, insights, stats: dict) -> str:
    q = question.lower()
    parts: list[str] = []

    if not retrieved and not insights:
        return "I couldn't find matching events for that question yet. Try different keywords or import more data."

    # Intent-aware grounded headline
    if any(k in q for k in ("food", "swiggy", "zomato", "delivery", "takeout")) and stats.get("peak_food_day"):
        pf = stats["peak_food_day"]
        parts.append(
            f"Across the last {stats['days']} days, food delivery totaled ₹{stats['food_delivery_spend']:,.0f} "
            f"(peak day: {pf['day']} at ₹{pf['amount']:,.0f})."
        )
    elif any(k in q for k in ("spend", "expense", "money", "cost", "budget")) and stats.get("peak_spend_day"):
        ps = stats["peak_spend_day"]
        parts.append(
            f"Total tracked spend over {stats['days']} days is ₹{stats['total_spend']:,.0f}, "
            f"with your biggest spend day on {ps['day']} (₹{ps['amount']:,.0f})."
        )
    elif any(k in q for k in ("sleep", "tired", "rest", "late")) and stats.get("lowest_sleep_day"):
        ls = stats["lowest_sleep_day"]
        parts.append(
            f"Your average sleep is {stats['avg_sleep']} hrs/night over {stats['days']} days. "
            f"Your shortest night was {ls['day']} ({ls['hours']} hrs)."
        )
    elif any(k in q for k in ("commit", "code", "github", "coding", "work")) and stats.get("peak_commit_day"):
        pc = stats["peak_commit_day"]
        parts.append(
            f"You logged {stats['total_commits']} commits across {stats['days']} days. "
            f"Your peak coding day was {pc['day']} ({pc['commits']} commits)."
        )
    else:
        parts.append(
            f"Found {len(retrieved)} closely matching event(s)"
            + (f" and {len(insights)} verified insight(s)" if insights else "")
            + " in your memory spine."
        )

    if insights:
        parts.append("Key statistical pattern: " + insights[0].headline + f" ({insights[0].explanation})")

    if retrieved:
        top_refs = []
        for item in retrieved[:4]:
            ev = item.event
            val = f" ({ev.numeric_value} {ev.unit})" if ev.numeric_value is not None else ""
            top_refs.append(f"{ev.local_date}: {ev.title}{val}")
        parts.append("Top cited events — " + " · ".join(top_refs) + ".")

    return "\n\n".join(parts)


def synthesize_answer(*, question: str, retrieved, insights, stats: dict) -> tuple[str, str]:
    provider = getattr(settings, "DIGITWIN_LLM_PROVIDER", "none").lower().strip()
    context = _build_context_block(retrieved, insights, stats)

    if provider == "gemini":
        try:
            return _call_gemini(question, context), "gemini"
        except Exception as exc:
            logger.warning("Gemini provider failed, falling back to local: %s", exc)
    elif provider == "ollama":
        try:
            return _call_ollama(question, context), "ollama"
        except Exception as exc:
            logger.warning("Ollama provider failed, falling back to local: %s", exc)

    return _synthesize_local(question, retrieved, insights, stats), "local-grounded"

"""Hybrid retrieval (TF-IDF cosine similarity + keyword boost) & RAG pipeline.

Works 100% offline on SQLite with scikit-learn out of the box.
When migrating to Postgres + pgvector, swap the scorer inside `hybrid_search()`
to query HNSW vector distance while keeping the exact same return contract.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from django.db.models import Q
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from apps.insights.models import Insight
from apps.timeline.models import DailySnapshot, LifeEvent

from .llm import synthesize_answer
from .models import MemoryQueryLog

TOKEN_RE = re.compile(r"[a-z0-9]+")
STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "what", "when", "where",
    "how", "did", "does", "have", "has", "had", "was", "were", "are", "you", "your",
    "my", "me", "i", "on", "in", "at", "to", "of", "is", "it", "a", "an", "most", "show",
}


@dataclass(slots=True)
class RetrievedEvent:
    event: LifeEvent
    score: float
    vector_score: float
    keyword_score: float


def _event_to_doc(ev: LifeEvent) -> str:
    tags = " ".join(t.slug.replace("-", " ") for t in ev.tags.all())
    val = f"{ev.numeric_value} {ev.unit}" if ev.numeric_value is not None else ""
    return " ".join(
        part
        for part in (
            ev.local_date.isoformat(),
            ev.local_date.strftime("%B %d"),
            ev.get_event_type_display(),
            ev.title,
            ev.summary,
            ev.source.name,
            tags,
            val,
        )
        if part
    )


def _query_tokens(text: str) -> set[str]:
    return {tok for tok in TOKEN_RE.findall(text.lower()) if tok not in STOPWORDS and len(tok) > 1}


def hybrid_search(
    owner,
    query: str,
    *,
    top_k: int = 8,
    event_type: str = "",
) -> list[RetrievedEvent]:
    """Rank LifeEvents by hybrid semantic (TF-IDF n-gram cosine) + keyword overlap."""
    cleaned = (query or "").strip()
    if not cleaned:
        return []

    qs = (
        LifeEvent.objects.filter(owner=owner)
        .select_related("source")
        .prefetch_related("tags")
        .order_by("-occurred_at")
    )
    if event_type:
        qs = qs.filter(event_type=event_type)

    events = list(qs[:2500])
    if not events:
        return []

    docs = [_event_to_doc(ev) for ev in events]
    vectorizer = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, stop_words="english")
    matrix = vectorizer.fit_transform(docs)
    q_vec = vectorizer.transform([cleaned])
    vec_scores = cosine_similarity(q_vec, matrix).ravel()

    q_toks = _query_tokens(cleaned)
    ranked: list[RetrievedEvent] = []
    for idx, ev in enumerate(events):
        v_score = float(vec_scores[idx])
        doc_low = docs[idx].lower()
        kw_hits = sum(1 for tok in q_toks if tok in doc_low)
        k_score = (kw_hits / len(q_toks)) if q_toks else 0.0
        combined = (0.65 * v_score) + (0.35 * k_score)
        if combined > 0.01:
            ranked.append(
                RetrievedEvent(
                    event=ev,
                    score=round(combined, 4),
                    vector_score=round(v_score, 4),
                    keyword_score=round(k_score, 4),
                )
            )

    ranked.sort(key=lambda r: (r.score, r.event.occurred_at.timestamp()), reverse=True)
    return ranked[:top_k]


def _match_insights(owner, query: str, limit: int = 3) -> list[Insight]:
    q_toks = _query_tokens(query)
    if not q_toks:
        return []
    cond = Q()
    for tok in q_toks:
        cond |= Q(headline__icontains=tok) | Q(explanation__icontains=tok) | Q(metric_a__icontains=tok)
    return list(
        Insight.objects.filter(owner=owner)
        .exclude(status=Insight.Status.DISMISSED)
        .filter(cond)
        .order_by("-effect_size")[:limit]
    )


def _snapshot_summary_stats(owner) -> dict:
    snaps = list(DailySnapshot.objects.filter(owner=owner).order_by("-day")[:120])
    if not snaps:
        return {}
    sleeps = [s.sleep_hours for s in snaps if s.sleep_hours is not None]
    total_spend = sum(float(s.total_spend) for s in snaps)
    food_spend = sum(float(s.food_delivery_spend) for s in snaps)
    commits = sum(s.commit_count for s in snaps)
    peak_food = max(snaps, key=lambda s: float(s.food_delivery_spend))
    peak_spend = max(snaps, key=lambda s: float(s.total_spend))
    lowest_sleep = min((s for s in snaps if s.sleep_hours is not None), key=lambda s: s.sleep_hours, default=None)
    peak_commits = max(snaps, key=lambda s: s.commit_count)
    return {
        "days": len(snaps),
        "avg_sleep": round(float(np.mean(sleeps)), 2) if sleeps else None,
        "total_spend": round(total_spend, 2),
        "food_delivery_spend": round(food_spend, 2),
        "total_commits": commits,
        "peak_food_day": {"day": peak_food.day.isoformat(), "amount": float(peak_food.food_delivery_spend)},
        "peak_spend_day": {"day": peak_spend.day.isoformat(), "amount": float(peak_spend.total_spend)},
        "lowest_sleep_day": (
            {"day": lowest_sleep.day.isoformat(), "hours": lowest_sleep.sleep_hours} if lowest_sleep else None
        ),
        "peak_commit_day": {"day": peak_commits.day.isoformat(), "commits": peak_commits.commit_count},
    }


def ask_my_twin(owner, question: str, *, top_k: int = 8) -> dict:
    """Run hybrid retrieval + insight matching + pluggable LLM/grounded synthesis."""
    cleaned = (question or "").strip()
    retrieved = hybrid_search(owner, cleaned, top_k=top_k)
    matched_insights = _match_insights(owner, cleaned, limit=3)
    stats = _snapshot_summary_stats(owner)

    answer, provider_used = synthesize_answer(
        question=cleaned,
        retrieved=retrieved,
        insights=matched_insights,
        stats=stats,
    )

    top_score = retrieved[0].score if retrieved else 0.0
    log = MemoryQueryLog.objects.create(
        owner=owner,
        question=cleaned[:500],
        answer=answer,
        provider_used=provider_used,
        cited_event_ids=[str(r.event.id) for r in retrieved],
        top_score=top_score,
    )
    return {
        "query_log": log,
        "question": cleaned,
        "answer": answer,
        "provider": provider_used,
        "retrieved": retrieved,
        "matched_insights": matched_insights,
    }

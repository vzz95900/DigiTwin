"""JSON API endpoints for DigiTwin hybrid semantic search and RAG Q&A."""
from __future__ import annotations

import json

from django.conf import settings
from django.contrib.auth import get_user_model
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .retriever import ask_my_twin, hybrid_search

User = get_user_model()


def _resolve_api_user(request: HttpRequest):
    if request.user.is_authenticated:
        return request.user
    return None


@csrf_exempt
@require_POST
def search_api(request: HttpRequest) -> JsonResponse:
    owner = _resolve_api_user(request)
    if not owner:
        return JsonResponse({"error": "Authentication required."}, status=401)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return JsonResponse({"error": f"Invalid JSON: {exc}"}, status=400)

    query = str(payload.get("query") or "").strip()
    top_k = max(1, min(int(payload.get("top_k", 8)), 25))
    event_type = str(payload.get("event_type") or "").strip()

    results = hybrid_search(owner, query, top_k=top_k, event_type=event_type)
    return JsonResponse(
        {
            "query": query,
            "count": len(results),
            "results": [
                {
                    "id": str(r.event.id),
                    "local_date": r.event.local_date.isoformat(),
                    "event_type": r.event.event_type,
                    "title": r.event.title,
                    "summary": r.event.summary,
                    "numeric_value": str(r.event.numeric_value) if r.event.numeric_value is not None else None,
                    "unit": r.event.unit,
                    "score": r.score,
                    "vector_score": r.vector_score,
                    "keyword_score": r.keyword_score,
                }
                for r in results
            ],
        }
    )


@csrf_exempt
@require_POST
def ask_api(request: HttpRequest) -> JsonResponse:
    owner = _resolve_api_user(request)
    if not owner:
        return JsonResponse({"error": "Authentication required."}, status=401)
    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return JsonResponse({"error": f"Invalid JSON: {exc}"}, status=400)

    question = str(payload.get("question") or "").strip()
    if not question:
        return JsonResponse({"error": "'question' is required."}, status=400)

    result = ask_my_twin(owner, question, top_k=max(1, min(int(payload.get("top_k", 8)), 15)))
    return JsonResponse(
        {
            "query_id": str(result["query_log"].id),
            "question": result["question"],
            "answer": result["answer"],
            "provider": result["provider"],
            "insights": [ins.headline for ins in result["matched_insights"]],
            "citations": [
                {
                    "id": str(r.event.id),
                    "local_date": r.event.local_date.isoformat(),
                    "title": r.event.title,
                    "score": r.score,
                }
                for r in result["retrieved"]
            ],
        }
    )

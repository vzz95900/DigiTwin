from django.conf import settings
from django.db import connection
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render

from apps.connectors.models import DataSource, IngestionRun
from apps.timeline.models import DailySnapshot, LifeEvent, Tag


def _get_system_status() -> dict:
    db_ok = True
    db_error = None
    counts = {"events": 0, "snapshots": 0, "sources": 0, "tags": 0, "runs": 0}
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        counts = {
            "events": LifeEvent.objects.count(),
            "snapshots": DailySnapshot.objects.count(),
            "sources": DataSource.objects.count(),
            "tags": Tag.objects.count(),
            "runs": IngestionRun.objects.count(),
        }
    except Exception as exc:  # pragma: no cover - surfaced in health payload
        db_ok = False
        db_error = str(exc)

    engine = settings.DATABASES["default"]["ENGINE"].rsplit(".", 1)[-1]
    return {
        "status": "ok" if db_ok else "degraded",
        "service": "digitwin",
        "version": settings.DIGITWIN_VERSION,
        "database": {
            "ok": db_ok,
            "engine": engine,
            "error": db_error,
        },
        "counts": counts,
        "llm_provider": settings.DIGITWIN_LLM_PROVIDER,
        "debug": settings.DEBUG,
    }


def health_check(request: HttpRequest) -> JsonResponse:
    """Lightweight JSON health endpoint."""
    payload = _get_system_status()
    status_code = 200 if payload["database"]["ok"] else 503
    return JsonResponse(payload, status=status_code)


def privacy(request: HttpRequest) -> HttpResponse:
    """Public privacy policy page (also used for Google OAuth consent screen)."""
    return render(request, "core/privacy.html")


def home(request: HttpRequest) -> HttpResponse:
    """Command Center landing page."""
    roadmap = [
        ("Phase 0", "Project skeleton, custom User, split settings & health API", "done"),
        ("Phase 1", "Timeline spine, idempotent CSV importer & 120-day demo data", "done"),
        ("Phase 2", "Daily rollups + HTMX & Plotly command center", "done"),
        ("Phase 3", "Celery Beat pipelines & live connectors (GitHub, ICS, Webhooks)", "done"),
        ("Phase 4", "Statistical correlation & anomaly engine", "done"),
        ("Phase 5", "Semantic memory (hybrid RAG) & Ask My Twin", "done"),
        ("Phase 6", "Weekly Briefing/Roast reports & automation rules", "done"),
    ]
    return render(
        request,
        "core/home.html",
        {"health": _get_system_status(), "roadmap": roadmap},
    )

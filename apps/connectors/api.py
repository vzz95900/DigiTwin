"""HMAC-SHA256 authenticated webhook ingestion API for DigiTwin.

Security design:
- Every webhook DataSource stores a random secret encrypted inside DataSource.encrypted_config.
- Callers sign the raw request body with HMAC-SHA256 and send:
    X-DigiTwin-Signature: sha256=<hex_digest>
- Constant-time comparison via hmac.compare_digest prevents timing attacks.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal, InvalidOperation

from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.timeline.models import LifeEvent

from .adapters.base import NormalizedEvent
from .models import DataSource
from .services import ingest_normalized_events


def compute_webhook_signature(secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _verify_signature(secret: str, body: bytes, header_value: str) -> bool:
    if not secret or not header_value:
        return False
    expected = compute_webhook_signature(secret, body)
    return hmac.compare_digest(expected, header_value.strip())


def _parse_webhook_event(item: dict, idx: int) -> NormalizedEvent:
    event_type = str(item.get("event_type") or LifeEvent.EventType.NOTE).strip()
    valid_types = {choice[0] for choice in LifeEvent.EventType.choices}
    if event_type not in valid_types:
        raise ValueError(f"Event #{idx}: unsupported event_type '{event_type}'.")

    title = str(item.get("title") or "").strip()
    if not title:
        raise ValueError(f"Event #{idx}: 'title' is required.")

    raw_ts = item.get("occurred_at")
    if raw_ts:
        occurred_at = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=dt_timezone.utc)
    else:
        occurred_at = datetime.now(dt_timezone.utc)

    num_val = None
    if item.get("numeric_value") not in (None, ""):
        try:
            num_val = Decimal(str(item["numeric_value"]))
        except InvalidOperation as exc:
            raise ValueError(f"Event #{idx}: invalid numeric_value '{item['numeric_value']}'.") from exc

    dur = item.get("duration_seconds")
    duration_seconds = int(dur) if dur not in (None, "") else None
    external_id = str(item.get("external_id") or f"{event_type}:{occurred_at.isoformat()}:{title}")

    return NormalizedEvent(
        fingerprint=f"webhook:{external_id}",
        event_type=event_type,
        occurred_at=occurred_at,
        title=title[:255],
        summary=str(item.get("summary") or ""),
        duration_seconds=duration_seconds,
        numeric_value=num_val,
        unit=str(item.get("unit") or ""),
        tags=[str(t).strip().lower() for t in (item.get("tags") or []) if str(t).strip()],
        metadata=item.get("metadata") if isinstance(item.get("metadata"), dict) else {},
        raw_payload=item,
    )


@csrf_exempt
@require_POST
def ingest_webhook(request: HttpRequest, source_id) -> JsonResponse:
    """Ingest a single event JSON object or {"events": [...]} via HMAC signature."""
    source = DataSource.objects.filter(id=source_id, is_active=True).first()
    if not source:
        return JsonResponse({"error": "Active DataSource not found."}, status=404)

    config = source.get_config()
    secret = (config.get("webhook_secret") or "").strip()
    sig_header = request.headers.get("X-DigiTwin-Signature", "")
    if not _verify_signature(secret, request.body, sig_header):
        return JsonResponse({"error": "Invalid or missing X-DigiTwin-Signature."}, status=401)

    try:
        payload = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return JsonResponse({"error": f"Invalid JSON body: {exc}"}, status=400)

    raw_items = payload.get("events") if isinstance(payload, dict) and "events" in payload else [payload]
    if not isinstance(raw_items, list):
        return JsonResponse({"error": "'events' must be a JSON array."}, status=400)

    events: list[NormalizedEvent] = []
    errors: list[str] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            errors.append(f"Event #{idx}: expected JSON object.")
            continue
        try:
            events.append(_parse_webhook_event(item, idx))
        except ValueError as exc:
            errors.append(str(exc))

    run = ingest_normalized_events(source, events, errors)
    return JsonResponse(
        {
            "run_id": str(run.id),
            "status": run.status,
            "created": run.created_count,
            "skipped": run.skipped_count,
            "errors": run.error_count,
        },
        status=200 if run.error_count == 0 else 207,
    )

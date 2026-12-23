"""Celery background tasks for scheduled connector syncing.

Falls back gracefully if Celery is not installed in lightweight local dev mode.
"""
from __future__ import annotations

import logging

from .models import DataSource
from .services import sync_live_source

logger = logging.getLogger(__name__)

try:
    from celery import shared_task
except ImportError:  # pragma: no cover - allows importing tasks without celery
    def shared_task(*_args, **_kwargs):
        def decorator(fn):
            return fn
        return decorator


@shared_task(bind=True, autoretry_for=(Exception,), retry_backoff=True, retry_kwargs={"max_retries": 3})
def sync_data_source_task(self, source_id: str) -> dict:
    """Sync a single active DataSource with exponential backoff retries."""
    source = DataSource.objects.get(id=source_id, is_active=True)
    run = sync_live_source(source)
    logger.info("Synced %s: +%d / skip %d", source.name, run.created_count, run.skipped_count)
    return {
        "source_id": str(source.id),
        "status": run.status,
        "created": run.created_count,
        "skipped": run.skipped_count,
    }


@shared_task
def sync_all_active_sources_task() -> int:
    """Periodic Celery Beat dispatcher queueing all pollable live sources."""
    pollable = DataSource.objects.filter(
        is_active=True,
        connector_type__in=[
            DataSource.ConnectorType.GITHUB,
            DataSource.ConnectorType.CALENDAR,
        ],
    )
    queued = 0
    for src in pollable:
        cfg = src.get_config()
        if src.connector_type == DataSource.ConnectorType.GITHUB and cfg.get("username"):
            sync_data_source_task.delay(str(src.id))
            queued += 1
        elif src.connector_type == DataSource.ConnectorType.CALENDAR and cfg.get("ics_url"):
            sync_data_source_task.delay(str(src.id))
            queued += 1
    return queued

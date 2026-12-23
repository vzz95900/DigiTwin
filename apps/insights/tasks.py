"""Celery Beat task for nightly behavioral correlation & anomaly recomputation."""
from __future__ import annotations

import logging

from django.contrib.auth import get_user_model

from .engine import compute_insights

logger = logging.getLogger(__name__)

try:
    from celery import shared_task
except ImportError:  # pragma: no cover
    def shared_task(*_args, **_kwargs):
        def decorator(fn):
            return fn
        return decorator


@shared_task
def recompute_all_insights_task() -> int:
    User = get_user_model()
    processed = 0
    for user in User.objects.filter(is_active=True):
        result = compute_insights(user)
        logger.info("Insights recomputed for %s: %s", user.username, result)
        processed += 1
    return processed

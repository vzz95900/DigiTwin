from __future__ import annotations

import logging

from django.contrib.auth import get_user_model

from .services import generate_weekly_report

logger = logging.getLogger(__name__)

try:
    from celery import shared_task
except ImportError:  # pragma: no cover
    def shared_task(*_args, **_kwargs):
        def decorator(fn):
            return fn
        return decorator


@shared_task
def generate_weekly_reports_task() -> int:
    User = get_user_model()
    count = 0
    for user in User.objects.filter(is_active=True):
        try:
            generate_weekly_report(user)
            count += 1
        except ValueError as exc:
            logger.info("Skipped weekly report for %s: %s", user.username, exc)
    return count

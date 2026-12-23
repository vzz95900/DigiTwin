"""Gracefully expose Celery app when celery is installed.

This lets local SQLite dev run cleanly without requiring Redis/Celery,
while Docker & production automatically load the Celery worker & Beat app.
"""
try:
    from .celery import app as celery_app
except ImportError:  # pragma: no cover - celery optional in local SQLite mode
    celery_app = None

__all__ = ("celery_app",)

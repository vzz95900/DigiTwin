"""Celery application config for DigiTwin background pipelines & Beat schedules.

Run locally/in Docker with:
  celery -A config worker -l info
  celery -A config beat -l info
"""
import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.prod")

app = Celery("digitwin")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()

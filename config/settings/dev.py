"""Local development settings (zero-friction SQLite default)."""
import os

from .base import *  # noqa: F401, F403

DEBUG = os.getenv("DJANGO_DEBUG", "true").lower() == "true"

# Use Postgres if DIGITWIN_USE_POSTGRES=true, otherwise local SQLite so devs can start immediately.
if os.getenv("DIGITWIN_USE_POSTGRES", "false").lower() == "true":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("POSTGRES_DB", "digitwin"),
            "USER": os.getenv("POSTGRES_USER", "digitwin"),
            "PASSWORD": os.getenv("POSTGRES_PASSWORD", "digitwin_local_dev"),
            "HOST": os.getenv("POSTGRES_HOST", "localhost"),
            "PORT": os.getenv("POSTGRES_PORT", "5432"),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }

EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
CORS_ALLOW_ALL_ORIGINS = True

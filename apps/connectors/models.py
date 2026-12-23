from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedUUIDModel

from .crypto import decrypt_json, encrypt_json


class DataSource(TimeStampedUUIDModel):
    """Represents a connected life data source (Bank CSV, GitHub, Spotify, etc.)."""

    class ConnectorType(models.TextChoices):
        BANK_CSV = "bank_csv", "Bank CSV Export"
        GMAIL_RECEIPTS = "gmail_receipts", "Gmail Receipts"
        SLEEP_TRACKER = "sleep_tracker", "Sleep Tracker"
        GITHUB = "github", "GitHub"
        WAKATIME = "wakatime", "WakaTime"
        CALENDAR = "calendar", "Calendar (Google / ICS)"
        GOOGLE_CALENDAR = "google_calendar", "Google Calendar (Live)"
        SPOTIFY = "spotify", "Spotify"
        BROWSER_HISTORY = "browser_history", "Browser History"
        YOUTUBE_HISTORY = "youtube_history", "YouTube History"
        GOOGLE_MAPS = "google_maps", "Google Maps Timeline"
        WEBHOOK = "webhook", "Custom Webhook"

    class AuthMode(models.TextChoices):
        NONE = "none", "File Upload / None"
        API_KEY = "api_key", "API Key / Token"
        OAUTH = "oauth", "OAuth 2.0"
        HMAC = "hmac", "Webhook HMAC"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="data_sources",
    )
    name = models.CharField(max_length=120)
    connector_type = models.CharField(max_length=32, choices=ConnectorType.choices)
    auth_mode = models.CharField(
        max_length=16, choices=AuthMode.choices, default=AuthMode.NONE
    )
    encrypted_config = models.BinaryField(
        blank=True,
        null=True,
        editable=False,
        help_text="Fernet-encrypted JSON containing API tokens, OAuth creds, or column maps.",
    )
    is_active = models.BooleanField(default=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "echoos_data_sources"
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["owner", "name"], name="uniq_source_owner_name")
        ]

    def set_config(self, payload: dict) -> None:
        self.encrypted_config = encrypt_json(payload)

    def get_config(self) -> dict:
        return decrypt_json(self.encrypted_config)

    @property
    def has_secrets(self) -> bool:
        return bool(self.encrypted_config)

    def __str__(self) -> str:
        return f"{self.name} ({self.get_connector_type_display()})"


class IngestionRun(TimeStampedUUIDModel):
    """Audit log capturing every import or sync execution."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        SUCCESS = "success", "Success"
        PARTIAL = "partial", "Partial"
        FAILED = "failed", "Failed"

    source = models.ForeignKey(
        DataSource,
        on_delete=models.CASCADE,
        related_name="ingestion_runs",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    created_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    error_count = models.PositiveIntegerField(default=0)
    error_log = models.TextField(blank=True, default="")
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "echoos_ingestion_runs"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.source.name} — {self.status} (+{self.created_count} / skip {self.skipped_count})"

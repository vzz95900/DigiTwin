import hashlib
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils.text import slugify

from apps.core.models import TimeStampedUUIDModel


def compute_dedup_hash(source_id: object, fingerprint: str) -> str:
    """Return a deterministic SHA-256 hex digest for idempotent ingestion.

    Uploading the same bank CSV twice (or re-polling the same GitHub commit)
    produces the exact same hash, so Postgres/SQLite safely ignores duplicates.
    """
    raw = f"{source_id}:{fingerprint.strip().lower()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


class Tag(TimeStampedUUIDModel):
    name = models.CharField(max_length=64, unique=True)
    slug = models.SlugField(max_length=64, unique=True, blank=True)
    color = models.CharField(max_length=16, default="#6366f1")
    is_auto = models.BooleanField(
        default=False,
        help_text="True when created automatically by a connector/categorizer.",
    )

    class Meta:
        db_table = "echoos_tags"
        ordering = ["name"]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.name


class LifeEvent(TimeStampedUUIDModel):
    """Unified, normalized record for anything that happens in your digital life."""

    class EventType(models.TextChoices):
        EXPENSE = "expense", "Expense"
        INCOME = "income", "Income"
        SLEEP = "sleep", "Sleep Session"
        COMMIT = "commit", "GitHub Commit"
        MEETING = "meeting", "Calendar Meeting"
        TRACK_PLAYED = "track_played", "Music Track Played"
        PAGE_VISIT = "page_visit", "Browser Visit"
        PLACE_VISIT = "place_visit", "Location / Place Visit"
        CODING = "coding", "Coding Activity"
        NOTE = "note", "Personal Note"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="life_events",
    )
    source = models.ForeignKey(
        "connectors.DataSource",
        on_delete=models.CASCADE,
        related_name="events",
    )
    dedup_hash = models.CharField(
        max_length=64,
        unique=True,
        help_text="SHA-256 fingerprint guaranteeing idempotent imports.",
    )
    event_type = models.CharField(max_length=24, choices=EventType.choices, db_index=True)
    occurred_at = models.DateTimeField(db_index=True)
    local_date = models.DateField(
        db_index=True,
        help_text="Date in the owner's timezone for accurate daily rollups.",
    )
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)
    numeric_value = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Amount spent, hours slept, lines changed, etc.",
    )
    unit = models.CharField(max_length=24, blank=True, default="")
    title = models.CharField(max_length=255)
    summary = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)
    raw_payload = models.JSONField(
        default=dict,
        blank=True,
        help_text="Original unparsed source record kept for lossless reprocessing.",
    )
    tags = models.ManyToManyField(Tag, blank=True, related_name="events")

    class Meta:
        db_table = "echoos_life_events"
        ordering = ["-occurred_at"]
        indexes = [
            models.Index(fields=["owner", "local_date", "event_type"]),
            models.Index(fields=["source", "occurred_at"]),
        ]

    def __str__(self) -> str:
        return f"[{self.event_type}] {self.title} ({self.local_date})"


class DailySnapshot(TimeStampedUUIDModel):
    """Pre-aggregated daily rollup powering fast dashboards and correlations."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="daily_snapshots",
    )
    day = models.DateField(db_index=True)
    sleep_hours = models.FloatField(null=True, blank=True)
    total_spend = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    food_delivery_spend = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    meeting_count = models.PositiveIntegerField(default=0)
    meeting_hours = models.FloatField(default=0.0)
    commit_count = models.PositiveIntegerField(default=0)
    tracks_played = models.PositiveIntegerField(default=0)
    late_night_browse_mins = models.PositiveIntegerField(default=0)
    extra_metrics = models.JSONField(default=dict, blank=True)

    class Meta:
        db_table = "echoos_daily_snapshots"
        ordering = ["-day"]
        constraints = [
            models.UniqueConstraint(fields=["owner", "day"], name="uniq_snapshot_owner_day")
        ]

    def __str__(self) -> str:
        return f"{self.owner.username} @ {self.day}"

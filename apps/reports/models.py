from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedUUIDModel


class WeeklyReport(TimeStampedUUIDModel):
    """Stores a weekly digital-twin digest in both Briefing and Roast tones."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="weekly_reports",
    )
    week_start = models.DateField(db_index=True)
    week_end = models.DateField()
    metrics_payload = models.JSONField(default=dict, blank=True)
    briefing_text = models.TextField()
    roast_text = models.TextField()
    provider_used = models.CharField(max_length=32, default="local-template")
    generated_at = models.DateTimeField()

    class Meta:
        db_table = "digitwin_weekly_reports"
        ordering = ["-week_start"]
        constraints = [
            models.UniqueConstraint(fields=["owner", "week_start"], name="uniq_report_owner_week")
        ]

    def __str__(self) -> str:
        return f"{self.owner.username} — Week of {self.week_start}"

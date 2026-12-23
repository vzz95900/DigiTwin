from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedUUIDModel


class Insight(TimeStampedUUIDModel):
    """Statistically grounded behavioral correlation, threshold, or anomaly."""

    class InsightType(models.TextChoices):
        CORRELATION = "correlation", "Correlation"
        THRESHOLD = "threshold", "Threshold Comparison"
        ANOMALY = "anomaly", "Anomaly"

    class Strength(models.TextChoices):
        STRONG = "strong", "Strong"
        MODERATE = "moderate", "Moderate"
        NOTABLE = "notable", "Notable"

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        BOOKMARKED = "bookmarked", "Bookmarked"
        DISMISSED = "dismissed", "Dismissed"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="insights",
    )
    fingerprint = models.CharField(
        max_length=128,
        help_text="Stable key so recomputations update metrics without erasing user status.",
    )
    insight_type = models.CharField(max_length=16, choices=InsightType.choices, db_index=True)
    strength = models.CharField(max_length=16, choices=Strength.choices, default=Strength.NOTABLE)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE, db_index=True)

    metric_a = models.CharField(max_length=48)
    metric_b = models.CharField(max_length=48, blank=True, default="")
    lag_days = models.PositiveSmallIntegerField(default=0)

    correlation_r = models.FloatField(null=True, blank=True)
    p_value = models.FloatField(null=True, blank=True)
    effect_size = models.FloatField(
        null=True,
        blank=True,
        help_text="Percentage delta for threshold comparisons, or z-score for anomalies.",
    )
    sample_size = models.PositiveIntegerField(default=0)
    anomaly_date = models.DateField(null=True, blank=True)

    headline = models.CharField(max_length=255)
    explanation = models.TextField()
    computed_at = models.DateTimeField()

    class Meta:
        db_table = "digitwin_insights"
        ordering = ["-computed_at", "-effect_size"]
        constraints = [
            models.UniqueConstraint(fields=["owner", "fingerprint"], name="uniq_insight_owner_fp")
        ]

    def __str__(self) -> str:
        return f"[{self.insight_type}] {self.headline}"

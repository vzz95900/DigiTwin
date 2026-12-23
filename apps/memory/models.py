from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedUUIDModel


class MemoryQueryLog(TimeStampedUUIDModel):
    """Stores 'Ask My Twin' Q&A interactions with cited event IDs for auditability."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="memory_queries",
    )
    question = models.CharField(max_length=500)
    answer = models.TextField()
    provider_used = models.CharField(max_length=32, default="local-grounded")
    cited_event_ids = models.JSONField(default=list, blank=True)
    top_score = models.FloatField(default=0.0)

    class Meta:
        db_table = "digitwin_memory_queries"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.owner.username}: {self.question[:60]}"

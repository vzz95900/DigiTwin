import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """Custom DigiTwin user model supporting email verification & Google OAuth."""

    class ReportTone(models.TextChoices):
        BRIEFING = "briefing", "Briefing (Coach)"
        ROAST = "roast", "Roast Mode"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    timezone = models.CharField(
        max_length=64,
        default="Asia/Kolkata",
        help_text="IANA timezone used to bucket LifeEvents into accurate DailySnapshots.",
    )
    preferred_report_tone = models.CharField(
        max_length=16,
        choices=ReportTone.choices,
        default=ReportTone.ROAST,
    )
    email_verified = models.BooleanField(
        default=False,
        help_text="Must be True before password login succeeds.",
    )
    google_sub = models.CharField(
        max_length=128,
        blank=True,
        default="",
        db_index=True,
        help_text="Google OpenID Connect 'sub' identifier when linked via Continue with Google.",
    )
    avatar_url = models.URLField(blank=True, default="")

    class Meta:
        db_table = "echoos_users"

    def __str__(self) -> str:
        return self.email or self.username

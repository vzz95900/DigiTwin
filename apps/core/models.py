import uuid

from django.db import models


class TimeStampedUUIDModel(models.Model):
    """Abstract base model giving every DigiTwin record a UUID PK and timestamps.

    Why UUIDs? Safe to expose in APIs/URLs (no enumerable IDs like /events/1)
    and easy to merge exports across multiple machines without collisions.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

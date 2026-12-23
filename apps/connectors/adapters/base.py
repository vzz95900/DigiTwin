"""Base contract for all DigiTwin data connectors."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any


@dataclass(slots=True)
class NormalizedEvent:
    """Intermediate DTO produced by every connector before hitting the DB."""

    fingerprint: str
    event_type: str
    occurred_at: datetime
    title: str
    summary: str = ""
    duration_seconds: int | None = None
    numeric_value: Decimal | None = None
    unit: str = ""
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    raw_payload: dict[str, Any] = field(default_factory=dict)


class BaseConnector(ABC):
    """Every connector translates raw third-party payloads into NormalizedEvents."""

    def __init__(self, source) -> None:
        self.source = source

    @abstractmethod
    def parse(self, raw_input: Any) -> tuple[list[NormalizedEvent], list[str]]:
        """Return (parsed_events, error_messages)."""

"""Flexible, idempotent Bank CSV importer with automatic merchant categorization."""
from __future__ import annotations

import csv
import io
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from apps.timeline.models import LifeEvent

from .base import BaseConnector, NormalizedEvent

# Simple keyword -> tag rules (easily extendable via DataSource config later)
CATEGORY_RULES: list[tuple[tuple[str, ...], str]] = [
    (("swiggy", "zomato", "uber eats", "ubereats", "doordash", "dominos", "mcdonald"), "food-delivery"),
    (("starbucks", "blue tokai", "cafe", "coffee", "third wave"), "coffee"),
    (("uber", "ola", "rapido", "metro", "fuel", "shell", "petrol"), "transport"),
    (("amazon", "flipkart", "myntra", "apple store", "shopping"), "shopping"),
    (("netflix", "spotify", "youtube", "chatgpt", "openai", "cloud", "aws"), "subscription"),
    (("grocery", "blinkit", "zepto", "instamart", "bigbasket", "supermarket"), "groceries"),
    (("salary", "payroll", "refund", "interest credit"), "income"),
]

DATE_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y")


def _parse_datetime(raw: str, tz_name: str) -> datetime:
    value = raw.strip()
    tz = ZoneInfo(tz_name)
    for fmt in DATE_FORMATS:
        try:
            dt = datetime.strptime(value, fmt)
            return dt.replace(tzinfo=tz)
        except ValueError:
            continue
    # ISO-8601 fallback
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=tz)


def _auto_tags(description: str, explicit_category: str = "") -> list[str]:
    tags: list[str] = []
    haystack = f"{description} {explicit_category}".lower()
    for keywords, tag_slug in CATEGORY_RULES:
        if any(kw in haystack for kw in keywords):
            tags.append(tag_slug)
    if not tags and explicit_category.strip():
        tags.append(explicit_category.strip().lower().replace(" ", "-"))
    return sorted(set(tags))


class BankCSVConnector(BaseConnector):
    """Parses bank statements from CSV text or file-like objects.

    Expected default columns (customizable via DataSource encrypted config):
    - date
    - description
    - amount  (negative = expense, positive = income; OR use 'type' column)
    - category (optional)
    - currency (optional, defaults to INR)
    """

    def parse(self, raw_input: str | io.TextIOBase) -> tuple[list[NormalizedEvent], list[str]]:
        config = self.source.get_config()
        col_date = config.get("col_date", "date")
        col_desc = config.get("col_description", "description")
        col_amount = config.get("col_amount", "amount")
        col_category = config.get("col_category", "category")
        col_currency = config.get("col_currency", "currency")
        default_currency = config.get("currency", "INR")
        owner_tz = self.source.owner.timezone

        stream = io.StringIO(raw_input) if isinstance(raw_input, str) else raw_input
        reader = csv.DictReader(stream)

        events: list[NormalizedEvent] = []
        errors: list[str] = []

        for idx, row in enumerate(reader, start=2):  # row 1 is header
            try:
                raw_date = (row.get(col_date) or "").strip()
                desc = (row.get(col_desc) or "").strip()
                raw_amt = (row.get(col_amount) or "").replace(",", "").strip()
                if not raw_date or not desc or not raw_amt:
                    errors.append(f"Row {idx}: missing date, description, or amount.")
                    continue

                occurred_at = _parse_datetime(raw_date, owner_tz)
                amount = Decimal(raw_amt)
                currency = (row.get(col_currency) or default_currency).strip().upper()
                explicit_cat = (row.get(col_category) or "").strip()

                is_income = amount > 0
                event_type = LifeEvent.EventType.INCOME if is_income else LifeEvent.EventType.EXPENSE
                abs_amount = abs(amount).quantize(Decimal("0.01"))

                tags = _auto_tags(desc, explicit_cat)
                # Deterministic fingerprint so re-importing the same CSV never duplicates!
                fingerprint = f"bank:{occurred_at.isoformat()}:{desc}:{amount}:{currency}"

                events.append(
                    NormalizedEvent(
                        fingerprint=fingerprint,
                        event_type=event_type,
                        occurred_at=occurred_at,
                        title=desc,
                        summary=f"{'Received' if is_income else 'Spent'} {currency} {abs_amount} — {desc}",
                        numeric_value=abs_amount,
                        unit=currency,
                        tags=tags,
                        metadata={"category": explicit_cat or (tags[0] if tags else "uncategorized")},
                        raw_payload={k: v for k, v in row.items() if k is not None},
                    )
                )
            except (InvalidOperation, ValueError) as exc:
                errors.append(f"Row {idx}: {exc}")

        return events, errors

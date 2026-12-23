"""Gmail Receipts parser adapter (auto-extracts expenses from order/invoice emails)."""
from __future__ import annotations

import re
from datetime import datetime, timezone as dt_timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Any

import requests

from apps.timeline.models import LifeEvent

from .base import BaseConnector, NormalizedEvent
from .google_auth import get_valid_google_access_token

GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
RECEIPT_QUERY = (
    "newer_than:180d (subject:(receipt OR invoice OR order OR confirmation OR bill OR payment) "
    "OR from:(swiggy OR zomato OR uber OR ola OR amazon OR flipkart OR netflix OR spotify OR apple OR razorpay))"
)
AMOUNT_RE = re.compile(
    r"(?:INR|Rs\.?|₹|\$|USD)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
    re.IGNORECASE,
)

MERCHANT_TAGS: list[tuple[tuple[str, ...], str]] = [
    (("swiggy", "zomato", "uber eats", "doordash", "dominos"), "food-delivery"),
    (("uber", "ola", "rapido", "indigo", "makemytrip", "airbnb"), "transport"),
    (("amazon", "flipkart", "myntra", "meesho", "apple"), "shopping"),
    (("netflix", "spotify", "youtube", "chatgpt", "openai", "google cloud", "aws"), "subscription"),
    (("blinkit", "zepto", "instamart", "bigbasket"), "groceries"),
]


def _extract_amount(text: str) -> tuple[Decimal | None, str]:
    match = AMOUNT_RE.search(text or "")
    if not match:
        return None, "INR"
    prefix = match.group(0)
    currency = "USD" if ("$" in prefix or "USD" in prefix.upper()) else "INR"
    raw_num = match.group(1).replace(",", "")
    try:
        return Decimal(raw_num).quantize(Decimal("0.01")), currency
    except InvalidOperation:
        return None, currency


def _detect_tags(haystack: str) -> list[str]:
    low = haystack.lower()
    tags = ["gmail-receipt"]
    for keywords, slug in MERCHANT_TAGS:
        if any(k in low for k in keywords):
            tags.append(slug)
    return sorted(set(tags))


def fetch_gmail_receipt_messages(access_token: str, max_results: int = 40) -> list[dict[str, Any]]:
    headers = {"Authorization": f"Bearer {access_token}"}
    list_resp = requests.get(
        f"{GMAIL_BASE}/messages",
        headers=headers,
        params={"q": RECEIPT_QUERY, "maxResults": min(max_results, 100)},
        timeout=20,
    )
    list_resp.raise_for_status()
    ids = [m["id"] for m in (list_resp.json().get("messages") or []) if m.get("id")]

    messages: list[dict[str, Any]] = []
    for msg_id in ids:
        m_resp = requests.get(
            f"{GMAIL_BASE}/messages/{msg_id}",
            headers=headers,
            params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]},
            timeout=15,
        )
        if m_resp.status_code == 200:
            messages.append(m_resp.json())
    return messages


class GmailReceiptsConnector(BaseConnector):
    """Extracts structured expense events from Gmail receipt metadata."""

    def parse(self, raw_input: list[dict[str, Any]]) -> tuple[list[NormalizedEvent], list[str]]:
        events: list[NormalizedEvent] = []
        errors: list[str] = []

        for idx, msg in enumerate(raw_input):
            try:
                msg_id = str(msg.get("id") or f"idx-{idx}")
                hdrs = {
                    h.get("name", "").lower(): h.get("value", "")
                    for h in ((msg.get("payload") or {}).get("headers") or [])
                }
                subject = (hdrs.get("subject") or "Email Receipt").strip()
                sender = (hdrs.get("from") or "").strip()
                snippet = (msg.get("snippet") or "").strip()

                raw_date = hdrs.get("date") or ""
                if raw_date:
                    occurred_at = parsedate_to_datetime(raw_date)
                    if occurred_at.tzinfo is None:
                        occurred_at = occurred_at.replace(tzinfo=dt_timezone.utc)
                elif msg.get("internalDate"):
                    occurred_at = datetime.fromtimestamp(int(msg["internalDate"]) / 1000.0, tz=dt_timezone.utc)
                else:
                    occurred_at = datetime.now(dt_timezone.utc)

                combined = f"{subject} {snippet} {sender}"
                amount, currency = _extract_amount(combined)
                if amount is None:
                    # Skip receipt-like emails with no extractable monetary value
                    continue

                tags = _detect_tags(combined)
                events.append(
                    NormalizedEvent(
                        fingerprint=f"gmail:receipt:{msg_id}",
                        event_type=LifeEvent.EventType.EXPENSE,
                        occurred_at=occurred_at,
                        title=subject[:255],
                        summary=f"{sender} — {snippet}"[:500],
                        numeric_value=amount,
                        unit=currency,
                        tags=tags,
                        metadata={"message_id": msg_id, "sender": sender},
                        raw_payload={"id": msg_id, "headers": hdrs, "snippet": snippet},
                    )
                )
            except Exception as exc:
                errors.append(f"Gmail message #{idx}: {exc}")

        return events, errors

    def sync_live(self) -> tuple[list[NormalizedEvent], list[str]]:
        token = get_valid_google_access_token(self.source)
        raw_messages = fetch_gmail_receipt_messages(token)
        return self.parse(raw_messages)

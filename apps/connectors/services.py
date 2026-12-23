"""Ingestion orchestrator: idempotent bulk writes, tagging, audit logging, and rollups."""
from __future__ import annotations

from datetime import date, timezone as dt_timezone
from typing import Iterable
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils import timezone

from apps.timeline.models import LifeEvent, Tag, compute_dedup_hash
from apps.timeline.services import rebuild_daily_snapshots

from .adapters.base import NormalizedEvent
from .models import DataSource, IngestionRun


def _get_or_create_tags(tag_slugs: Iterable[str]) -> dict[str, Tag]:
    slugs = sorted({s.strip().lower() for s in tag_slugs if s and s.strip()})
    if not slugs:
        return {}
    existing = {t.slug: t for t in Tag.objects.filter(slug__in=slugs)}
    for slug in slugs:
        if slug not in existing:
            tag = Tag.objects.create(
                name=slug.replace("-", " ").title(),
                slug=slug,
                is_auto=True,
            )
            existing[slug] = tag
    return existing


def ingest_normalized_events(
    source: DataSource,
    events: list[NormalizedEvent],
    parse_errors: list[str] | None = None,
) -> IngestionRun:
    """Persist NormalizedEvents idempotently and update DailySnapshots.

    1. Compute deterministic dedup_hash for every event.
    2. Filter out hashes already stored in the DB so we know exact created vs skipped counts.
    3. Bulk-create new LifeEvents and attach auto-tags.
    4. Rebuild DailySnapshot rows only for the affected dates.
    5. Record an IngestionRun audit entry.
    """
    owner = source.owner
    owner_tz = ZoneInfo(owner.timezone)
    errors = list(parse_errors or [])

    run = IngestionRun.objects.create(
        source=source,
        status=IngestionRun.Status.RUNNING,
        started_at=timezone.now(),
    )

    try:
        hashed_items: list[tuple[str, NormalizedEvent]] = []
        seen_in_batch: set[str] = set()
        skipped_count = 0

        for item in events:
            dedup_hash = compute_dedup_hash(source.id, item.fingerprint)
            if dedup_hash in seen_in_batch:
                skipped_count += 1
                continue
            seen_in_batch.add(dedup_hash)
            hashed_items.append((dedup_hash, item))

        all_hashes = [h for h, _ in hashed_items]
        existing_hashes = set(
            LifeEvent.objects.filter(dedup_hash__in=all_hashes).values_list("dedup_hash", flat=True)
        )

        to_create: list[LifeEvent] = []
        tags_by_hash: dict[str, list[str]] = {}
        all_tag_slugs: set[str] = set()
        touched_days: set[date] = set()

        for dedup_hash, item in hashed_items:
            if dedup_hash in existing_hashes:
                skipped_count += 1
                continue

            occ_utc = (
                item.occurred_at.astimezone(dt_timezone.utc)
                if timezone.is_aware(item.occurred_at)
                else timezone.make_aware(item.occurred_at, dt_timezone.utc)
            )
            local_day = occ_utc.astimezone(owner_tz).date()
            touched_days.add(local_day)

            to_create.append(
                LifeEvent(
                    owner=owner,
                    source=source,
                    dedup_hash=dedup_hash,
                    event_type=item.event_type,
                    occurred_at=occ_utc,
                    local_date=local_day,
                    duration_seconds=item.duration_seconds,
                    numeric_value=item.numeric_value,
                    unit=item.unit,
                    title=item.title[:255],
                    summary=item.summary,
                    metadata=item.metadata,
                    raw_payload=item.raw_payload,
                )
            )
            if item.tags:
                tags_by_hash[dedup_hash] = item.tags
                all_tag_slugs.update(item.tags)

        with transaction.atomic():
            LifeEvent.objects.bulk_create(to_create, ignore_conflicts=True, batch_size=500)

            if tags_by_hash:
                tag_map = _get_or_create_tags(all_tag_slugs)
                event_map = {
                    ev.dedup_hash: ev.id
                    for ev in LifeEvent.objects.filter(dedup_hash__in=list(tags_by_hash.keys()))
                }
                through_model = LifeEvent.tags.through
                m2m_rows = []
                for d_hash, slugs in tags_by_hash.items():
                    ev_id = event_map.get(d_hash)
                    if not ev_id:
                        continue
                    for slug in set(slugs):
                        tag = tag_map.get(slug.strip().lower())
                        if tag:
                            m2m_rows.append(through_model(lifeevent_id=ev_id, tag_id=tag.id))
                if m2m_rows:
                    through_model.objects.bulk_create(m2m_rows, ignore_conflicts=True, batch_size=1000)

            if touched_days:
                rebuild_daily_snapshots(owner, days=touched_days)

            source.last_synced_at = timezone.now()
            source.save(update_fields=["last_synced_at", "updated_at"])

        created_count = len(to_create)
        run.created_count = created_count
        run.skipped_count = skipped_count
        run.error_count = len(errors)
        run.error_log = "\n".join(errors)
        run.status = (
            IngestionRun.Status.PARTIAL if errors else IngestionRun.Status.SUCCESS
        )
    except Exception as exc:
        run.status = IngestionRun.Status.FAILED
        run.error_count = len(errors) + 1
        run.error_log = "\n".join(errors + [f"Fatal error: {exc}"])
        raise
    finally:
        run.finished_at = timezone.now()
        run.save()

    return run


def sync_live_source(source: DataSource) -> IngestionRun:
    """Poll any live remote DataSource and ingest idempotently."""
    from .adapters.github import GitHubConnector
    from .adapters.gmail_receipts import GmailReceiptsConnector
    from .adapters.google_calendar import GoogleCalendarConnector
    from .adapters.ics_calendar import ICSCalendarConnector
    from .adapters.spotify import SpotifyConnector
    from .adapters.wakatime import WakaTimeConnector

    ct = source.connector_type
    if ct == DataSource.ConnectorType.GITHUB:
        events, errors = GitHubConnector(source).sync_live()
    elif ct == DataSource.ConnectorType.CALENDAR:
        events, errors = ICSCalendarConnector(source).sync_live()
    elif ct == DataSource.ConnectorType.GOOGLE_CALENDAR:
        events, errors = GoogleCalendarConnector(source).sync_live()
    elif ct == DataSource.ConnectorType.GMAIL_RECEIPTS:
        events, errors = GmailReceiptsConnector(source).sync_live()
    elif ct == DataSource.ConnectorType.SPOTIFY:
        events, errors = SpotifyConnector(source).sync_live()
    elif ct == DataSource.ConnectorType.WAKATIME:
        events, errors = WakaTimeConnector(source).sync_live()
    else:
        raise ValueError(f"Live sync is not supported for connector type '{ct}'.")

    return ingest_normalized_events(source, events, errors)


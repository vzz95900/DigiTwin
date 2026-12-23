"""Generate 120 realistic days of correlated Digital Twin data (idempotent).

Planted behavioral patterns so Phase 2 charts & Phase 4 stats have real signals:
1. Sleep < 6h AND 4+ meetings -> +45% food delivery spend & more stressed/lofi tracks.
2. Late-night browsing (> 45 mins) -> lower sleep hours the NEXT day & fewer commits.
3. Deep-work days (<= 1 meeting, >= 7h sleep) -> big spike in GitHub commits.
"""
from __future__ import annotations

import random
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.connectors.adapters.base import NormalizedEvent
from apps.connectors.models import DataSource
from apps.connectors.services import ingest_normalized_events
from apps.timeline.models import LifeEvent

FOOD_MERCHANTS = ["Swiggy - Biryani Box", "Zomato - Burger Club", "Swiggy - Ramen Lab", "Uber Eats - Thai Bowl"]
GENERAL_EXPENSES = [
    ("Blue Tokai Coffee", 240, 380, ["coffee"]),
    ("Blinkit Groceries", 450, 1200, ["groceries"]),
    ("Uber Ride", 140, 420, ["transport"]),
    ("Amazon Order", 600, 2400, ["shopping"]),
]
COMMIT_MESSAGES = [
    "feat: add pgvector similarity query",
    "fix: handle timezone offset in daily rollup",
    "refactor: extract idempotent ingestion service",
    "chore: update docker compose healthcheck",
    "feat: add correlation lag window support",
    "test: cover duplicate csv import edge case",
    "docs: document connector adapter contract",
]
TRACKS_CALM = ["Midnight Lo-Fi", "Rain on Glass", "Deep Focus Synth", "Ambient Code"]
TRACKS_STRESSED = ["Panic at the Deadline", "High BPM Espresso", "Overdrive Bass", "3AM Debug"]
SITES_LATE = ["reddit.com/r/programming", "youtube.com", "news.ycombinator.com", "x.com"]


class Command(BaseCommand):
    help = "Seed 120 days of synthetic, correlated life events for DigiTwin."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=120, help="Number of past days to generate.")
        parser.add_argument("--user", type=str, default="demo", help="Username to own seeded events.")
        parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducible data.")

    def handle(self, *args, **options):
        rng = random.Random(options["seed"])
        days_count = options["days"]
        User = get_user_model()

        owner, user_created = User.objects.get_or_create(
            username=options["user"],
            defaults={
                "email": f"{options['user']}@digitwin.local",
                "timezone": "Asia/Kolkata",
                "email_verified": True,
                "is_staff": True,
                "is_superuser": True,
            },
        )
        if user_created:
            owner.set_password("digitwin-demo")
            owner.save()
            self.stdout.write(
                self.style.NOTICE("Created demo admin user 'demo' (password: 'digitwin-demo').")
            )

        owner_tz = ZoneInfo(owner.timezone)
        source_specs = [
            ("Demo Bank CSV", DataSource.ConnectorType.BANK_CSV, DataSource.AuthMode.NONE),
            ("Demo Sleep Tracker", DataSource.ConnectorType.SLEEP_TRACKER, DataSource.AuthMode.API_KEY),
            ("Demo GitHub", DataSource.ConnectorType.GITHUB, DataSource.AuthMode.API_KEY),
            ("Demo Calendar", DataSource.ConnectorType.CALENDAR, DataSource.AuthMode.OAUTH),
            ("Demo Spotify", DataSource.ConnectorType.SPOTIFY, DataSource.AuthMode.OAUTH),
            ("Demo Browser History", DataSource.ConnectorType.BROWSER_HISTORY, DataSource.AuthMode.NONE),
        ]
        sources: dict[str, DataSource] = {}
        for name, ctype, auth in source_specs:
            src, _ = DataSource.objects.get_or_create(
                owner=owner,
                name=name,
                defaults={"connector_type": ctype, "auth_mode": auth},
            )
            if auth != DataSource.AuthMode.NONE and not src.has_secrets:
                src.set_config({"token": f"demo-encrypted-token-for-{ctype}"})
                src.save(update_fields=["encrypted_config"])
            sources[ctype] = src

        buckets: dict[str, list[NormalizedEvent]] = {k: [] for k in sources}
        today = timezone.now().astimezone(owner_tz).date()
        start_day = today - timedelta(days=days_count - 1)
        prev_late_browse_mins = 15

        for offset in range(days_count):
            day = start_day + timedelta(days=offset)
            is_weekend = day.weekday() >= 5

            # 1) Late-night browsing affects NEXT day's sleep!
            late_browse_mins = rng.randint(5, 95)
            sleep_penalty = max(0.0, (late_browse_mins_prev := prev_late_browse_mins) - 35) * 0.032
            base_sleep = 7.9 if is_weekend else 7.2
            sleep_hours = round(max(4.1, min(9.5, base_sleep - sleep_penalty + rng.gauss(0, 0.55))), 2)
            prev_late_browse_mins = late_browse_mins

            sleep_dt = datetime.combine(day, time(7, 15), tzinfo=owner_tz)
            buckets[DataSource.ConnectorType.SLEEP_TRACKER].append(
                NormalizedEvent(
                    fingerprint=f"sleep:{day.isoformat()}",
                    event_type=LifeEvent.EventType.SLEEP,
                    occurred_at=sleep_dt,
                    title=f"Sleep — {sleep_hours:.1f} hrs",
                    summary=f"Slept {sleep_hours:.1f} hours (prior night late browsing: {late_browse_mins_prev} mins)",
                    duration_seconds=int(sleep_hours * 3600),
                    numeric_value=Decimal(str(sleep_hours)),
                    unit="hours",
                    tags=["rested"] if sleep_hours >= 7.0 else ["sleep-deprived"],
                    metadata={"quality": "good" if sleep_hours >= 7.0 else "low"},
                )
            )

            # 2) Meetings (weekdays heavier)
            meeting_count = rng.randint(0, 1) if is_weekend else rng.choices([0, 1, 2, 3, 4, 5, 6], weights=[5, 10, 18, 22, 20, 15, 10])[0]
            for m_idx in range(meeting_count):
                dur_mins = rng.choice([30, 45, 60])
                m_dt = datetime.combine(day, time(10 + m_idx, 0), tzinfo=owner_tz)
                buckets[DataSource.ConnectorType.CALENDAR].append(
                    NormalizedEvent(
                        fingerprint=f"meeting:{day.isoformat()}:{m_idx}",
                        event_type=LifeEvent.EventType.MEETING,
                        occurred_at=m_dt,
                        title=rng.choice(["Sprint Sync", "Design Review", "1:1 Check-in", "Architecture Call", "Standup"]),
                        summary=f"{dur_mins}-minute calendar event",
                        duration_seconds=dur_mins * 60,
                        numeric_value=Decimal(str(dur_mins)),
                        unit="mins",
                        tags=["meeting", "heavy-load"] if meeting_count >= 4 else ["meeting"],
                    )
                )

            # 3) Planted correlation: low sleep + heavy meetings -> higher food delivery spend
            stressed_day = sleep_hours < 6.2 and meeting_count >= 3
            if rng.random() < (0.85 if stressed_day else 0.40):
                base_food = rng.uniform(520, 920) if stressed_day else rng.uniform(260, 540)
                food_amt = Decimal(f"{base_food:.2f}")
                merchant = rng.choice(FOOD_MERCHANTS)
                f_dt = datetime.combine(day, time(20, rng.randint(5, 55)), tzinfo=owner_tz)
                buckets[DataSource.ConnectorType.BANK_CSV].append(
                    NormalizedEvent(
                        fingerprint=f"expense:food:{day.isoformat()}",
                        event_type=LifeEvent.EventType.EXPENSE,
                        occurred_at=f_dt,
                        title=merchant,
                        summary=f"Food delivery INR {food_amt}",
                        numeric_value=food_amt,
                        unit="INR",
                        tags=["food-delivery", "impulse"] if stressed_day else ["food-delivery"],
                    )
                )

            if rng.random() < 0.55:
                name, lo, hi, tags = rng.choice(GENERAL_EXPENSES)
                amt = Decimal(f"{rng.uniform(lo, hi):.2f}")
                e_dt = datetime.combine(day, time(rng.randint(9, 19), rng.randint(0, 55)), tzinfo=owner_tz)
                buckets[DataSource.ConnectorType.BANK_CSV].append(
                    NormalizedEvent(
                        fingerprint=f"expense:gen:{day.isoformat()}:{name}",
                        event_type=LifeEvent.EventType.EXPENSE,
                        occurred_at=e_dt,
                        title=name,
                        summary=f"Spent INR {amt} at {name}",
                        numeric_value=amt,
                        unit="INR",
                        tags=tags,
                    )
                )

            # 4) Planted correlation: deep work (good sleep + few meetings) -> more GitHub commits
            deep_work_boost = 4 if (sleep_hours >= 7.0 and meeting_count <= 2) else 0
            commit_penalty = -2 if sleep_hours < 5.8 else 0
            commit_count = max(0, rng.randint(1, 5) + deep_work_boost + commit_penalty)
            for c_idx in range(commit_count):
                c_dt = datetime.combine(day, time(min(23, 11 + c_idx), rng.randint(0, 59)), tzinfo=owner_tz)
                msg = rng.choice(COMMIT_MESSAGES)
                buckets[DataSource.ConnectorType.GITHUB].append(
                    NormalizedEvent(
                        fingerprint=f"commit:{day.isoformat()}:{c_idx}",
                        event_type=LifeEvent.EventType.COMMIT,
                        occurred_at=c_dt,
                        title=msg,
                        summary=f"Pushed commit to digitwin/main: {msg}",
                        numeric_value=Decimal(str(rng.randint(12, 180))),
                        unit="lines",
                        tags=["deep-work", "coding"],
                    )
                )

            # 5) Spotify listening tracks
            track_count = rng.randint(6, 16) if stressed_day else rng.randint(3, 10)
            pool = TRACKS_STRESSED if stressed_day else TRACKS_CALM
            for t_idx in range(track_count):
                t_dt = datetime.combine(day, time(rng.randint(8, 22), rng.randint(0, 59)), tzinfo=owner_tz)
                buckets[DataSource.ConnectorType.SPOTIFY].append(
                    NormalizedEvent(
                        fingerprint=f"track:{day.isoformat()}:{t_idx}",
                        event_type=LifeEvent.EventType.TRACK_PLAYED,
                        occurred_at=t_dt,
                        title=rng.choice(pool),
                        duration_seconds=rng.randint(150, 260),
                        tags=["stressed-vibe"] if stressed_day else ["focus-vibe"],
                    )
                )

            # 6) Late-night browser session
            b_dt = datetime.combine(day, time(23, rng.randint(5, 50)), tzinfo=owner_tz)
            buckets[DataSource.ConnectorType.BROWSER_HISTORY].append(
                NormalizedEvent(
                    fingerprint=f"browse:late:{day.isoformat()}",
                    event_type=LifeEvent.EventType.PAGE_VISIT,
                    occurred_at=b_dt,
                    title=f"Late-night browsing ({rng.choice(SITES_LATE)})",
                    duration_seconds=late_browse_mins * 60,
                    numeric_value=Decimal(str(late_browse_mins)),
                    unit="mins",
                    tags=["late-night", "rabbit-hole"] if late_browse_mins > 45 else ["late-night"],
                    metadata={"is_late_night": True, "site": rng.choice(SITES_LATE)},
                )
            )

        total_created = 0
        total_skipped = 0
        for ctype, events in buckets.items():
            run = ingest_normalized_events(sources[ctype], events)
            total_created += run.created_count
            total_skipped += run.skipped_count

        self.stdout.write(
            self.style.SUCCESS(
                f"Seeded {days_count} days for '{owner.username}': "
                f"created={total_created}, skipped={total_skipped} (idempotent!)."
            )
        )

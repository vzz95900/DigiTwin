import json

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.connectors.adapters.browser_history import BrowserHistoryConnector
from apps.connectors.adapters.gmail_receipts import GmailReceiptsConnector
from apps.connectors.adapters.google_calendar import GoogleCalendarConnector
from apps.connectors.adapters.maps_timeline import GoogleMapsTimelineConnector
from apps.connectors.adapters.spotify import SpotifyConnector
from apps.connectors.adapters.wakatime import WakaTimeConnector
from apps.connectors.adapters.youtube_history import YouTubeHistoryConnector
from apps.connectors.models import DataSource
from apps.connectors.services import ingest_normalized_events
from apps.timeline.models import DailySnapshot

User = get_user_model()


class ExpandedAppConnectorsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="apps_tester",
            email="apps@example.com",
            password="secret",
            timezone="Asia/Kolkata",
            email_verified=True,
        )

    def _source(self, name, ctype):
        return DataSource.objects.create(owner=self.user, name=name, connector_type=ctype)

    def test_gmail_receipts_extracts_amount_and_tags(self):
        src = self._source("Gmail Receipts", DataSource.ConnectorType.GMAIL_RECEIPTS)
        msgs = [
            {
                "id": "m1",
                "snippet": "Your Swiggy order total was ₹485.50. Delivered!",
                "payload": {
                    "headers": [
                        {"name": "From", "value": "noreply@swiggy.in"},
                        {"name": "Subject", "value": "Order Confirmation #9821"},
                        {"name": "Date", "value": "Sun, 20 Dec 2026 21:15:00 +0530"},
                    ]
                },
            },
            {
                "id": "m2",
                "snippet": "Security notice with no dollar amount.",
                "payload": {"headers": [{"name": "Subject", "value": "Alert"}]},
            },
        ]
        events, errors = GmailReceiptsConnector(src).parse(msgs)
        self.assertEqual(errors, [])
        self.assertEqual(len(events), 1)
        self.assertEqual(str(events[0].numeric_value), "485.50")
        self.assertIn("food-delivery", events[0].tags)

        run1 = ingest_normalized_events(src, events, errors)
        run2 = ingest_normalized_events(src, events, errors)
        self.assertEqual(run1.created_count, 1)
        self.assertEqual(run2.skipped_count, 1)

    def test_google_calendar_connector_parses_duration_and_skips_cancelled(self):
        src = self._source("GCal", DataSource.ConnectorType.GOOGLE_CALENDAR)
        items = [
            {
                "id": "ev1",
                "status": "confirmed",
                "summary": "Deep Work Sprint",
                "start": {"dateTime": "2026-12-20T10:00:00+05:30"},
                "end": {"dateTime": "2026-12-20T11:30:00+05:30"},
            },
            {
                "id": "ev2",
                "status": "cancelled",
                "summary": "Old Sync",
                "start": {"dateTime": "2026-12-20T12:00:00+05:30"},
            },
        ]
        events, errors = GoogleCalendarConnector(src).parse(items)
        self.assertEqual(errors, [])
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].duration_seconds, 5400)
        self.assertIn("deep-work", events[0].tags)

    def test_spotify_connector_flags_late_night_tracks(self):
        src = self._source("Spotify", DataSource.ConnectorType.SPOTIFY)
        items = [
            {
                "played_at": "2026-12-20T18:10:00Z",  # 23:40 IST -> late-night
                "track": {
                    "id": "tr1",
                    "name": "Midnight City",
                    "duration_ms": 243000,
                    "artists": [{"name": "M83"}],
                    "album": {"name": "Hurry Up, We're Dreaming"},
                },
            }
        ]
        events, errors = SpotifyConnector(src).parse(items)
        self.assertEqual(errors, [])
        self.assertEqual(len(events), 1)
        self.assertIn("late-night", events[0].tags)
        self.assertEqual(events[0].duration_seconds, 243)

    def test_browser_history_updates_late_night_rollup(self):
        src = self._source("Chrome History", DataSource.ConnectorType.BROWSER_HISTORY)
        payload = {
            "Browser History": [
                {
                    "url": "https://www.reddit.com/r/python",
                    "title": "r/python",
                    "time_usec": 1797791400_000000,  # late night UTC/IST check
                },
                {
                    "url": "https://github.com/django/django",
                    "title": "Django GitHub",
                    "time": "2026-12-20T06:00:00Z",
                },
            ]
        }
        events, errors = BrowserHistoryConnector(src).parse(json.dumps(payload))
        self.assertEqual(errors, [])
        self.assertEqual(len(events), 2)
        run = ingest_normalized_events(src, events, errors)
        self.assertEqual(run.created_count, 2)

    def test_google_maps_timeline_supports_both_formats(self):
        src = self._source("Maps", DataSource.ConnectorType.GOOGLE_MAPS)
        payload = {
            "timelineObjects": [
                {
                    "placeVisit": {
                        "location": {"name": "Blue Tokai", "placeId": "p1", "address": "Indiranagar"},
                        "duration": {"startTimestamp": "2026-12-20T05:00:00Z", "endTimestamp": "2026-12-20T06:00:00Z"},
                    }
                }
            ],
            "semanticSegments": [
                {
                    "startTime": "2026-12-20T07:00:00Z",
                    "endTime": "2026-12-20T07:30:00Z",
                    "activity": {"distanceMeters": 8400, "topCandidate": {"type": "IN_PASSENGER_VEHICLE"}},
                }
            ],
        }
        events, errors = GoogleMapsTimelineConnector(src).parse(json.dumps(payload))
        self.assertEqual(errors, [])
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0].event_type, "place_visit")
        self.assertEqual(events[1].unit, "km")

    def test_wakatime_and_youtube_connectors(self):
        wt_src = self._source("WakaTime", DataSource.ConnectorType.WAKATIME)
        wt_data = [
            {
                "range": {"date": "2026-12-20"},
                "grand_total": {"total_seconds": 14400},
                "languages": [{"name": "Python"}, {"name": "HTML"}],
                "projects": [{"name": "DigiTwin"}],
            }
        ]
        wt_events, wt_err = WakaTimeConnector(wt_src).parse(wt_data)
        self.assertEqual(wt_err, [])
        self.assertEqual(len(wt_events), 1)
        self.assertEqual(str(wt_events[0].numeric_value), "4.00")
        self.assertIn("python", wt_events[0].tags)

        yt_src = self._source("YouTube", DataSource.ConnectorType.YOUTUBE_HISTORY)
        yt_data = [
            {
                "title": "Watched Django Architecture Deep Dive",
                "titleUrl": "https://www.youtube.com/watch?v=123",
                "time": "2026-12-20T18:30:00Z",  # 00:00 IST -> late-night!
                "subtitles": [{"name": "Backend Bytes"}],
            }
        ]
        yt_events, yt_err = YouTubeHistoryConnector(yt_src).parse(json.dumps(yt_data))
        self.assertEqual(yt_err, [])
        self.assertEqual(len(yt_events), 1)
        self.assertEqual(yt_events[0].title, "Django Architecture Deep Dive")
        self.assertIn("late-night", yt_events[0].tags)
        ingest_normalized_events(yt_src, yt_events, yt_err)
        self.assertTrue(DailySnapshot.objects.filter(owner=self.user, late_night_browse_mins__gt=0).exists())

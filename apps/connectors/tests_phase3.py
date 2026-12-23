import json
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.connectors.adapters.github import GitHubConnector
from apps.connectors.adapters.ics_calendar import ICSCalendarConnector
from apps.connectors.api import compute_webhook_signature
from apps.connectors.models import DataSource
from apps.connectors.services import ingest_normalized_events
from apps.timeline.models import DailySnapshot, LifeEvent

User = get_user_model()


class Phase3ConnectorsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="p3tester",
            password="secret",
            timezone="Asia/Kolkata",
        )

    def test_github_connector_parses_push_and_pr_idempotently(self):
        source = DataSource.objects.create(
            owner=self.user,
            name="Test GitHub",
            connector_type=DataSource.ConnectorType.GITHUB,
        )
        payload = [
            {
                "id": "evt-1",
                "type": "PushEvent",
                "repo": {"name": "octocat/digitwin"},
                "created_at": "2026-12-14T10:30:00Z",
                "payload": {
                    "ref": "refs/heads/main",
                    "commits": [
                        {"sha": "abc111", "message": "feat: add hmac webhook"},
                        {"sha": "def222", "message": "test: cover signature check"},
                    ],
                },
            },
            {
                "id": "evt-2",
                "type": "PullRequestEvent",
                "repo": {"name": "octocat/digitwin"},
                "created_at": "2026-12-14T12:00:00Z",
                "payload": {
                    "action": "opened",
                    "pull_request": {"number": 42, "title": "Phase 3 live connectors"},
                },
            },
        ]
        connector = GitHubConnector(source)
        ev1, err1 = connector.parse(payload)
        run1 = ingest_normalized_events(source, ev1, err1)
        self.assertEqual(run1.created_count, 3)
        self.assertEqual(run1.error_count, 0)

        ev2, err2 = connector.parse(payload)
        run2 = ingest_normalized_events(source, ev2, err2)
        self.assertEqual(run2.created_count, 0)
        self.assertEqual(run2.skipped_count, 3)

    def test_ics_connector_handles_folded_lines_tzid_and_duration(self):
        source = DataSource.objects.create(
            owner=self.user,
            name="Test Calendar",
            connector_type=DataSource.ConnectorType.CALENDAR,
        )
        ics_path = Path(settings.BASE_DIR) / "data" / "sample_calendar.ics"
        content = ics_path.read_text(encoding="utf-8")

        events, errors = ICSCalendarConnector(source).parse(content)
        self.assertEqual(errors, [])
        self.assertEqual(len(events), 3)

        run1 = ingest_normalized_events(source, events, errors)
        self.assertEqual(run1.created_count, 3)

        # Dec 14 has 30m + 90m = 120m = 2.0 meeting hours
        snap = DailySnapshot.objects.get(owner=self.user, day="2026-12-14")
        self.assertEqual(snap.meeting_count, 2)
        self.assertAlmostEqual(snap.meeting_hours, 2.0, places=2)

        # Verify folded DESCRIPTION survived intact
        standup = LifeEvent.objects.get(owner=self.user, title="Engineering Standup")
        self.assertIn("pgvector migration status", standup.summary)

        # Idempotency check
        run2 = ingest_normalized_events(source, events, errors)
        self.assertEqual(run2.created_count, 0)
        self.assertEqual(run2.skipped_count, 3)

    def test_hmac_webhook_security_and_idempotency(self):
        secret = "top-secret-hmac-key"
        source = DataSource.objects.create(
            owner=self.user,
            name="Shortcut Webhook",
            connector_type=DataSource.ConnectorType.WEBHOOK,
            auth_mode=DataSource.AuthMode.HMAC,
        )
        source.set_config({"webhook_secret": secret})
        source.save()

        url = reverse("connectors:webhook_ingest", args=[source.id])
        body = json.dumps(
            {
                "external_id": "shortcut-001",
                "event_type": "expense",
                "occurred_at": "2026-12-15T18:30:00Z",
                "title": "Cold Brew",
                "numeric_value": "260.00",
                "unit": "INR",
                "tags": ["coffee"],
            }
        ).encode("utf-8")

        # Missing signature -> 401
        r_missing = self.client.post(url, data=body, content_type="application/json")
        self.assertEqual(r_missing.status_code, 401)

        # Wrong signature -> 401
        r_bad = self.client.post(
            url,
            data=body,
            content_type="application/json",
            HTTP_X_DIGITWIN_SIGNATURE="sha256=deadbeef",
        )
        self.assertEqual(r_bad.status_code, 401)

        # Valid signature -> 200 created=1
        sig = compute_webhook_signature(secret, body)
        r_ok = self.client.post(
            url,
            data=body,
            content_type="application/json",
            HTTP_X_DIGITWIN_SIGNATURE=sig,
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json()["created"], 1)

        # Replaying the exact same webhook -> 200 created=0 skipped=1
        r_dup = self.client.post(
            url,
            data=body,
            content_type="application/json",
            HTTP_X_DIGITWIN_SIGNATURE=sig,
        )
        self.assertEqual(r_dup.status_code, 200)
        self.assertEqual(r_dup.json()["created"], 0)
        self.assertEqual(r_dup.json()["skipped"], 1)

    def test_sources_ui_ics_upload(self):
        self.client.force_login(self.user)
        ics_path = Path(settings.BASE_DIR) / "data" / "sample_calendar.ics"
        resp = self.client.post(
            reverse("dashboard:sources"),
            {
                "action": "import_ics",
                "source_name": "Uploaded Cal",
                "ics_file": SimpleUploadedFile(
                    "cal.ics",
                    ics_path.read_bytes(),
                    content_type="text/calendar",
                ),
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "+3 event(s)")

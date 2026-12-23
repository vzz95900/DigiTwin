from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.connectors.adapters.bank_csv import BankCSVConnector
from apps.connectors.models import DataSource, IngestionRun
from apps.connectors.services import ingest_normalized_events
from apps.timeline.models import DailySnapshot, LifeEvent

User = get_user_model()


class Phase1ConnectorsAndTimelineTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="tester",
            password="secret",
            timezone="Asia/Kolkata",
        )
        self.source = DataSource.objects.create(
            owner=self.user,
            name="Test Bank CSV",
            connector_type=DataSource.ConnectorType.BANK_CSV,
            auth_mode=DataSource.AuthMode.API_KEY,
        )

    def test_datasource_config_is_encrypted_at_rest(self):
        secret = "super-secret-oauth-token-123"
        self.source.set_config({"token": secret, "currency": "INR"})
        self.source.save()
        self.source.refresh_from_db()

        self.assertTrue(self.source.has_secrets)
        self.assertNotIn(secret.encode("utf-8"), bytes(self.source.encrypted_config))
        self.assertEqual(self.source.get_config()["token"], secret)

    def test_bank_csv_import_is_idempotent(self):
        csv_path = Path(settings.BASE_DIR) / "data" / "sample_bank_statement.csv"
        content = csv_path.read_text(encoding="utf-8")
        connector = BankCSVConnector(self.source)

        # Run 1: creates all 8 rows
        events1, errors1 = connector.parse(content)
        run1 = ingest_normalized_events(self.source, events1, errors1)
        self.assertEqual(run1.status, IngestionRun.Status.SUCCESS)
        self.assertEqual(run1.created_count, 8)
        self.assertEqual(run1.skipped_count, 0)
        self.assertEqual(LifeEvent.objects.count(), 8)

        # Run 2: skips 100% duplicates
        events2, errors2 = connector.parse(content)
        run2 = ingest_normalized_events(self.source, events2, errors2)
        self.assertEqual(run2.created_count, 0)
        self.assertEqual(run2.skipped_count, 8)
        self.assertEqual(LifeEvent.objects.count(), 8)

    def test_daily_snapshot_rolls_up_accurately(self):
        csv_text = (
            "date,description,amount,category,currency\n"
            "2026-12-10 20:00,Swiggy Order,-500.00,Food,INR\n"
            "2026-12-10 12:00,Uber Ride,-200.00,Transport,INR\n"
            "2026-12-10 09:00,Salary Credit,10000.00,Income,INR\n"
        )
        connector = BankCSVConnector(self.source)
        events, errors = connector.parse(csv_text)
        ingest_normalized_events(self.source, events, errors)

        # Add a second tag to the Swiggy order to prove M2M join never double-counts!
        swiggy = LifeEvent.objects.get(title="Swiggy Order")
        swiggy.tags.create(name="Impulse", slug="impulse", is_auto=False)

        from apps.timeline.services import rebuild_daily_snapshots

        rebuild_daily_snapshots(self.user)
        snap = DailySnapshot.objects.get(owner=self.user, day="2026-12-10")
        self.assertEqual(snap.total_spend, Decimal("700.00"))
        self.assertEqual(snap.food_delivery_spend, Decimal("500.00"))

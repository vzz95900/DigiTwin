from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from apps.connectors.models import DataSource
from apps.timeline.models import DailySnapshot, LifeEvent

User = get_user_model()


class DeploymentAndV11FeaturesTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_demo_sandbox_login_and_twin_popup(self):
        resp = self.client.post(reverse("accounts:demo_login"), follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, ">Demo<")
        self.assertContains(resp, "Recent Activity")
        self.assertContains(resp, "Connected Apps")
        self.assertNotContains(resp, "Avg Life Score")
        self.assertContains(resp, "twin-fab")
        self.assertContains(resp, "twin-popup")

    def test_quick_add_event_updates_timeline_and_snapshot(self):
        user = User.objects.create_user(
            username="logger",
            email="logger@example.com",
            password="StrongPassword!1",
            email_verified=True,
        )
        self.client.force_login(user)
        resp = self.client.post(
            reverse("dashboard:quick_add_event"),
            {
                "event_type": "expense",
                "title": "Swiggy Midnight Biryani",
                "numeric_value": "420.50",
                "local_date": "2026-12-20",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Swiggy Midnight Biryani")
        snap = DailySnapshot.objects.get(owner=user, day="2026-12-20")
        self.assertEqual(float(snap.food_delivery_spend), 420.50)

    def test_login_rate_limiter_triggers_429(self):
        url = reverse("accounts:resend_verification")
        for _ in range(5):
            r = self.client.post(url, {"email": "nobody@example.com"})
            self.assertEqual(r.status_code, 200)
        blocked = self.client.post(url, {"email": "nobody@example.com"})
        self.assertEqual(blocked.status_code, 429)

    def test_onboarding_empty_state_and_one_click_seed(self):
        user = User.objects.create_user(
            username="freshuser",
            email="fresh@example.com",
            password="StrongPassword!1",
            email_verified=True,
        )
        self.client.force_login(user)

        empty = self.client.get(reverse("dashboard:overview"))
        self.assertEqual(empty.status_code, 200)
        self.assertContains(empty, "Get started in 3 quick steps")
        self.assertContains(empty, "Load Sample Data")

        seeded = self.client.post(reverse("dashboard:load_sample_data"), follow=True)
        self.assertEqual(seeded.status_code, 200)
        self.assertContains(seeded, "Daily Spending Breakdown")
        self.assertGreater(LifeEvent.objects.filter(owner=user).count(), 100)

    def test_settings_preferences_export_wipe_and_delete(self):
        user = User.objects.create_user(
            username="privacyuser",
            email="privacy@example.com",
            password="StrongPassword!1",
            email_verified=True,
        )
        self.client.force_login(user)
        self.client.post(reverse("dashboard:load_sample_data"))

        # Update preferences
        self.client.post(
            reverse("dashboard:settings"),
            {
                "action": "update_profile",
                "first_name": "Priya",
                "timezone": "UTC",
                "preferred_report_tone": "briefing",
            },
        )
        user.refresh_from_db()
        self.assertEqual(user.first_name, "Priya")
        self.assertEqual(user.timezone, "UTC")
        self.assertEqual(user.preferred_report_tone, "briefing")

        # Full JSON export
        export = self.client.get(reverse("dashboard:export_all_data"))
        self.assertEqual(export.status_code, 200)
        self.assertTrue(export["Content-Type"].startswith("application/json"))
        data = export.json()
        self.assertEqual(data["profile"]["email"], "privacy@example.com")
        self.assertGreater(len(data["events"]), 100)

        # Wipe a single source
        src = DataSource.objects.filter(owner=user).first()
        src_events_before = LifeEvent.objects.filter(owner=user, source=src).count()
        self.assertGreater(src_events_before, 0)
        self.client.post(
            reverse("dashboard:settings"),
            {"action": "wipe_source", "source_id": str(src.id)},
        )
        self.assertFalse(DataSource.objects.filter(id=src.id).exists())

        # Wrong confirmation does NOT delete account
        self.client.post(
            reverse("dashboard:settings"),
            {"action": "delete_account", "confirm_delete": "no"},
        )
        self.assertTrue(User.objects.filter(id=user.id).exists())

        # Exact DELETE removes account + cascades all data
        del_resp = self.client.post(
            reverse("dashboard:settings"),
            {"action": "delete_account", "confirm_delete": "DELETE"},
        )
        self.assertRedirects(del_resp, reverse("accounts:login"), fetch_redirect_response=False)
        self.assertFalse(User.objects.filter(id=user.id).exists())
        self.assertEqual(DailySnapshot.objects.filter(owner_id=user.id).count(), 0)

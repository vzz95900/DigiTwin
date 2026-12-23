from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.timeline.models import LifeEvent

User = get_user_model()


class Phase2DashboardTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo_data", days=35, user="demo", seed=7)
        cls.user = User.objects.get(username="demo")

    def test_overview_renders_kpis_and_charts(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse("dashboard:overview"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Your Activity")
        self.assertContains(resp, "chart-spend-timeline")
        self.assertContains(resp, "chart-sleep-food")
        self.assertContains(resp, "chart-browse-sleep-lag")

    def test_overview_htmx_partial_returns_fragment(self):
        self.client.force_login(self.user)
        resp = self.client.get(
            reverse("dashboard:overview") + "?days=30",
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "<!DOCTYPE html>")
        self.assertContains(resp, "30 days tracked")

    def test_timeline_filter_and_csv_export(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse("dashboard:timeline") + "?type=commit")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "GitHub Commit")

        export = self.client.get(reverse("dashboard:export_events_csv") + "?type=sleep")
        self.assertEqual(export.status_code, 200)
        self.assertTrue(export["Content-Type"].startswith("text/csv"))
        lines = export.content.decode("utf-8").strip().splitlines()
        self.assertEqual(len(lines), 36)  # 1 header + 35 sleep events

    def test_event_detail_page_shows_raw_and_hash(self):
        self.client.force_login(self.user)
        ev = LifeEvent.objects.filter(owner=self.user).first()
        resp = self.client.get(reverse("dashboard:event_detail", args=[ev.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, ev.dedup_hash)

    def test_sources_browser_csv_upload_is_idempotent(self):
        self.client.force_login(self.user)
        csv_bytes = (
            b"date,description,amount,category,currency\n"
            b"2026-12-15 21:00,Swiggy Midnight Momos,-390.00,Food,INR\n"
        )
        before = LifeEvent.objects.filter(owner=self.user).count()

        r1 = self.client.post(
            reverse("dashboard:sources"),
            {
                "source_name": "Browser Upload Bank",
                "currency": "INR",
                "csv_file": SimpleUploadedFile("bank.csv", csv_bytes, content_type="text/csv"),
            },
            follow=True,
        )
        self.assertEqual(r1.status_code, 200)
        self.assertContains(r1, "+1 new event(s) added")
        self.assertEqual(LifeEvent.objects.filter(owner=self.user).count(), before + 1)

        r2 = self.client.post(
            reverse("dashboard:sources"),
            {
                "source_name": "Browser Upload Bank",
                "currency": "INR",
                "csv_file": SimpleUploadedFile("bank.csv", csv_bytes, content_type="text/csv"),
            },
            follow=True,
        )
        self.assertContains(r2, "1 duplicate(s) skipped")
        self.assertEqual(LifeEvent.objects.filter(owner=self.user).count(), before + 1)

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.insights.engine import compute_insights
from apps.reports.models import WeeklyReport
from apps.reports.services import generate_weekly_report

User = get_user_model()


class Phase6ReportsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo_data", days=28, user="demo", seed=5)
        cls.user = User.objects.get(username="demo")
        compute_insights(cls.user)

    def test_generate_weekly_report_creates_briefing_and_roast(self):
        rep = generate_weekly_report(self.user)
        self.assertEqual(WeeklyReport.objects.filter(owner=self.user).count(), 1)
        self.assertIn("Sleep:", rep.briefing_text)
        self.assertIn("Hall of Shame", rep.roast_text)
        self.assertIn("current", rep.metrics_payload)
        self.assertIn("deltas", rep.metrics_payload)

    def test_reports_dashboard_and_tone_toggle(self):
        self.client.force_login(self.user)
        post_resp = self.client.post(reverse("dashboard:reports"), follow=True)
        self.assertEqual(post_resp.status_code, 200)
        self.assertContains(post_resp, "Generated report")

        roast_resp = self.client.get(reverse("dashboard:reports") + "?tone=roast")
        self.assertEqual(roast_resp.status_code, 200)
        self.assertContains(roast_resp, "Weekly Roast")

        brief_resp = self.client.get(reverse("dashboard:reports") + "?tone=briefing")
        self.assertEqual(brief_resp.status_code, 200)
        self.assertContains(brief_resp, "Coach Briefing")

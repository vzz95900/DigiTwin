from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.insights.engine import compute_insights
from apps.insights.models import Insight
from apps.timeline.models import DailySnapshot

User = get_user_model()


class Phase4InsightsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo_data", days=90, user="demo", seed=99)
        cls.user = User.objects.get(username="demo")

    def test_engine_discovers_correlations_and_preserves_user_status(self):
        result1 = compute_insights(self.user)
        self.assertGreater(result1["correlations"], 0)
        self.assertGreater(result1["thresholds"], 0)

        # Ensure tautology pairs are excluded
        tautologies = Insight.objects.filter(
            owner=self.user,
            metric_a__in=["total_spend", "food_delivery_spend"],
            metric_b__in=["total_spend", "food_delivery_spend"],
        )
        self.assertFalse(tautologies.exists())

        # Bookmark one insight and dismiss another, then recompute
        items = list(Insight.objects.filter(owner=self.user)[:2])
        items[0].status = Insight.Status.BOOKMARKED
        items[0].save()
        items[1].status = Insight.Status.DISMISSED
        items[1].save()

        compute_insights(self.user)
        items[0].refresh_from_db()
        items[1].refresh_from_db()
        self.assertEqual(items[0].status, Insight.Status.BOOKMARKED)
        self.assertEqual(items[1].status, Insight.Status.DISMISSED)

    def test_engine_flags_extreme_anomaly(self):
        latest = DailySnapshot.objects.filter(owner=self.user).order_by("-day").first()
        latest.total_spend = Decimal("45000.00")
        latest.save()

        compute_insights(self.user)
        anom = Insight.objects.filter(
            owner=self.user,
            insight_type=Insight.InsightType.ANOMALY,
            metric_a="total_spend",
            anomaly_date=latest.day,
        ).first()
        self.assertIsNotNone(anom)
        self.assertGreater(anom.effect_size, 2.2)

    def test_insights_dashboard_and_status_toggle(self):
        compute_insights(self.user)
        self.client.force_login(self.user)

        resp = self.client.get(reverse("dashboard:insights"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "chart-corr-heatmap")
        self.assertContains(resp, "Cross-Domain Correlation Matrix")

        item = Insight.objects.filter(owner=self.user).first()
        post_resp = self.client.post(
            reverse("dashboard:insight_update_status", args=[item.id]),
            {"status": "bookmarked"},
        )
        self.assertEqual(post_resp.status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, Insight.Status.BOOKMARKED)

import json
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.automations.engine import evaluate_condition, evaluate_rule
from apps.automations.models import AutomationRule, RuleExecutionLog
from apps.timeline.models import DailySnapshot

User = get_user_model()


class Phase6AutomationsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="auto_user", password="secret")
        self.snap = DailySnapshot.objects.create(
            owner=self.user,
            day=date(2026, 12, 18),
            sleep_hours=5.2,
            total_spend=Decimal("1200.00"),
            food_delivery_spend=Decimal("750.00"),
            meeting_count=4,
            meeting_hours=3.5,
            commit_count=2,
            tracks_played=9,
            late_night_browse_mins=68,
        )

    def test_safe_condition_evaluator_handles_nesting_and_rejects_bad_fields(self):
        ctx = {"sleep_hours": 5.2, "meeting_count": 4, "food_delivery_spend": 750.0}
        tree = {
            "op": "and",
            "rules": [
                {"field": "sleep_hours", "cmp": "lt", "value": 6.0},
                {"op": "or", "rules": [{"field": "meeting_count", "cmp": "gte", "value": 4}]},
            ],
        }
        self.assertTrue(evaluate_condition(tree, ctx))
        self.assertFalse(evaluate_condition({"field": "__import__", "cmp": "eq", "value": 1}, ctx))
        self.assertFalse(evaluate_condition({"field": "sleep_hours", "cmp": "gt", "value": 8}, ctx))

    def test_dry_run_and_cooldown_protection(self):
        rule = AutomationRule.objects.create(
            owner=self.user,
            name="Stressed Day Alert",
            condition_tree={"field": "sleep_hours", "cmp": "lt", "value": 6.0},
            action_type=AutomationRule.ActionType.LOG_ALERT,
            cooldown_minutes=720,
        )

        # Dry run matches but does NOT set last_triggered_at
        dry = evaluate_rule(rule, self.snap, dry_run=True)
        self.assertEqual(dry.status, RuleExecutionLog.Status.DRY_RUN)
        self.assertTrue(dry.matched)
        rule.refresh_from_db()
        self.assertIsNone(rule.last_triggered_at)

        # First real run triggers
        run1 = evaluate_rule(rule, self.snap, dry_run=False)
        self.assertEqual(run1.status, RuleExecutionLog.Status.TRIGGERED)

        # Immediate second run hits cooldown
        run2 = evaluate_rule(rule, self.snap, dry_run=False)
        self.assertEqual(run2.status, RuleExecutionLog.Status.SKIPPED_COOLDOWN)

    def test_automations_ui_create_and_dry_run(self):
        self.client.force_login(self.user)
        resp = self.client.post(
            reverse("dashboard:automations"),
            {
                "action": "create",
                "name": "Late Browse Guard",
                "action_type": "log_alert",
                "cooldown_minutes": "360",
                "condition_tree": json.dumps({"field": "late_night_browse_mins", "cmp": "gt", "value": 45}),
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Late Browse Guard")
        rule = AutomationRule.objects.get(owner=self.user, name="Late Browse Guard")

        dry_resp = self.client.post(
            reverse("dashboard:automations"),
            {"action": "dry_run", "rule_id": str(rule.id)},
            follow=True,
        )
        self.assertContains(dry_resp, "DRY_RUN")

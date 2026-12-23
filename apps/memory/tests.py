import json

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.insights.engine import compute_insights
from apps.memory.models import MemoryQueryLog
from apps.memory.retriever import ask_my_twin, hybrid_search

User = get_user_model()


class Phase5MemoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo_data", days=45, user="demo", seed=123)
        cls.user = User.objects.get(username="demo")
        compute_insights(cls.user)

    def test_hybrid_search_ranks_food_delivery_and_filters_type(self):
        results = hybrid_search(self.user, "swiggy food delivery", top_k=5)
        self.assertGreater(len(results), 0)
        self.assertTrue(all(r.score > 0 for r in results))
        self.assertTrue(any("food" in r.event.summary.lower() or "swiggy" in r.event.title.lower() for r in results))

        sleep_only = hybrid_search(self.user, "sleep hours", top_k=5, event_type="sleep")
        self.assertTrue(all(r.event.event_type == "sleep" for r in sleep_only))

    @override_settings(DIGITWIN_LLM_PROVIDER="none")
    def test_ask_my_twin_logs_answer_with_citations(self):
        out = ask_my_twin(self.user, "When did I spend the most on food delivery?")
        self.assertEqual(out["provider"], "local-grounded")
        self.assertIn("food delivery", out["answer"].lower())
        self.assertGreater(len(out["retrieved"]), 0)
        self.assertEqual(MemoryQueryLog.objects.filter(owner=self.user).count(), 1)

    @override_settings(DIGITWIN_LLM_PROVIDER="none")
    def test_memory_page_and_json_apis(self):
        self.client.force_login(self.user)

        page = self.client.post(
            reverse("dashboard:memory"),
            {"question": "What hurts my sleep the most?"},
        )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Grounded Answer")
        self.assertContains(page, "Cited Memory Sources")

        s_resp = self.client.post(
            reverse("memory:search_api"),
            data=json.dumps({"query": "github commit", "top_k": 4}),
            content_type="application/json",
        )
        self.assertEqual(s_resp.status_code, 200)
        self.assertEqual(s_resp.json()["count"], 4)

        a_resp = self.client.post(
            reverse("memory:ask_api"),
            data=json.dumps({"question": "Show my coding commits"}),
            content_type="application/json",
        )
        self.assertEqual(a_resp.status_code, 200)
        self.assertIn("answer", a_resp.json())
        self.assertGreater(len(a_resp.json()["citations"]), 0)

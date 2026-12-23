from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.accounts.tokens import make_email_verification_token

User = get_user_model()


class AccountsAuthFlowTests(TestCase):
    def test_protected_dashboard_redirects_anonymous_users_to_login(self):
        for route in ("dashboard:overview", "dashboard:insights", "dashboard:memory", "dashboard:reports", "dashboard:automations"):
            resp = self.client.get(reverse(route))
            self.assertEqual(resp.status_code, 302)
            self.assertIn("/auth/login/", resp["Location"])

    def test_email_signup_requires_verification_before_login(self):
        # 1. Sign up
        resp = self.client.post(
            reverse("accounts:signup"),
            {
                "full_name": "Aarav Sharma",
                "email": "aarav@example.com",
                "password": "StrongPassword!99",
                "password_confirm": "StrongPassword!99",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Check your inbox")
        self.assertEqual(len(mail.outbox), 1)

        user = User.objects.get(email="aarav@example.com")
        self.assertFalse(user.email_verified)

        # 2. Password login blocked while unverified
        login_blocked = self.client.post(
            reverse("accounts:login"),
            {"identifier": "aarav@example.com", "password": "StrongPassword!99"},
        )
        self.assertEqual(login_blocked.status_code, 200)
        self.assertContains(login_blocked, "verify your email address")
        self.assertFalse(login_blocked.wsgi_request.user.is_authenticated)

        # 3. Tampered token rejected
        bad = self.client.get(reverse("accounts:verify_email", args=["invalid:token"]), follow=True)
        self.assertContains(bad, "invalid")

        # 4. Valid signed token verifies & signs user in
        token = make_email_verification_token(user)
        ok = self.client.get(reverse("accounts:verify_email", args=[token]), follow=True)
        self.assertEqual(ok.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.email_verified)
        self.assertTrue(ok.wsgi_request.user.is_authenticated)

        # 5. Logout & log back in with email
        self.client.post(reverse("accounts:logout"))
        relogin = self.client.post(
            reverse("accounts:login"),
            {"identifier": "aarav@example.com", "password": "StrongPassword!99"},
        )
        self.assertRedirects(relogin, "/", fetch_redirect_response=False)

    def test_google_login_shows_setup_page_when_unconfigured(self):
        with self.settings(GOOGLE_CLIENT_ID="", GOOGLE_CLIENT_SECRET=""):
            resp = self.client.get(reverse("accounts:google_login"))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "Google OAuth Setup")

    @patch("apps.accounts.views.requests.get")
    @patch("apps.accounts.views.requests.post")
    def test_google_oauth_flow_creates_verified_user_and_validates_state(self, mock_post, mock_get):
        with self.settings(GOOGLE_CLIENT_ID="test-cid", GOOGLE_CLIENT_SECRET="test-secret"):
            start = self.client.get(reverse("accounts:google_login"))
            self.assertEqual(start.status_code, 302)
            self.assertIn("accounts.google.com/o/oauth2/v2/auth", start["Location"])
            state = self.client.session["google_oauth_state"]

            # Bad state rejected
            bad = self.client.get(reverse("accounts:google_callback") + "?code=abc&state=wrong", follow=True)
            self.assertContains(bad, "Invalid OAuth state")

            # Re-initiate to store fresh state
            self.client.get(reverse("accounts:google_login"))
            state = self.client.session["google_oauth_state"]

            tok_resp = MagicMock()
            tok_resp.json.return_value = {"access_token": "fake-access-token"}
            tok_resp.raise_for_status.return_value = None
            mock_post.return_value = tok_resp

            info_resp = MagicMock()
            info_resp.json.return_value = {
                "sub": "google-sub-12345",
                "email": "maya@gmail.com",
                "email_verified": True,
                "given_name": "Maya",
                "family_name": "Rao",
                "picture": "https://example.com/avatar.png",
            }
            info_resp.raise_for_status.return_value = None
            mock_get.return_value = info_resp

            cb = self.client.get(reverse("accounts:google_callback") + f"?code=goodcode&state={state}")
            self.assertRedirects(cb, "/", fetch_redirect_response=False)

            user = User.objects.get(email="maya@gmail.com")
            self.assertTrue(user.email_verified)
            self.assertEqual(user.google_sub, "google-sub-12345")
            self.assertEqual(user.first_name, "Maya")

    def test_memory_api_requires_authentication(self):
        resp = self.client.post(
            reverse("memory:search_api"),
            data='{"query": "swiggy"}',
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 401)

    def test_session_persists_for_at_least_30_days(self):
        user = User.objects.create_user(
            username="longsession",
            email="long@example.com",
            password="StrongPassword!99",
            email_verified=True,
        )
        resp = self.client.post(
            reverse("accounts:login"),
            {"identifier": "long@example.com", "password": "StrongPassword!99"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertGreaterEqual(self.client.session.get_expiry_age(), 60 * 60 * 24 * 30 - 60)

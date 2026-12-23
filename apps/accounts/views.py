"""Authentication views: Email Login + Verification & Continue with Google (OAuth 2.0)."""
from __future__ import annotations

import hmac
import secrets
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.core.mail import send_mail
from django.core.management import call_command
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .forms import EmailLoginForm, EmailSignupForm, _unique_username_from_email
from .ratelimit import rate_limit_post
from .tokens import make_email_verification_token, parse_email_verification_token

User = get_user_model()

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"


def _safe_next(request: HttpRequest) -> str:
    candidate = request.POST.get("next") or request.GET.get("next") or "/"
    if url_has_allowed_host_and_scheme(candidate, allowed_hosts={request.get_host()}):
        return candidate
    return "/"


def _google_configured() -> bool:
    return bool(
        getattr(settings, "GOOGLE_CLIENT_ID", "")
        and getattr(settings, "GOOGLE_CLIENT_SECRET", "")
    )


def _google_redirect_uri(request: HttpRequest) -> str:
    configured = getattr(settings, "GOOGLE_REDIRECT_URI", "") or ""
    if configured:
        return configured
    return request.build_absolute_uri(reverse("accounts:google_callback"))


def _send_verification_email(request: HttpRequest, user) -> str:
    token = make_email_verification_token(user)
    verify_url = request.build_absolute_uri(reverse("accounts:verify_email", args=[token]))
    send_mail(
        subject="Verify your DigiTwin email address",
        message=(
            f"Hi {user.first_name or user.username},\n\n"
            f"Click the link below to verify your email and activate your DigiTwin account "
            f"(valid for 24 hours):\n\n{verify_url}\n\n"
            f"If you didn't request this, you can safely ignore this email."
        ),
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[user.email],
        fail_silently=False,
    )
    return verify_url


@rate_limit_post(scope="auth_login", limit=15, window_seconds=300)
def login_view(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated:
        return redirect("dashboard:overview")

    next_url = _safe_next(request)
    form = EmailLoginForm(request.POST or None, request=request)
    show_resend = False

    if request.method == "POST":
        if form.is_valid():
            login(request, form.user)
            return redirect(next_url)
        if form.user is not None and not form.user.email_verified:
            show_resend = True

    return render(
        request,
        "accounts/login.html",
        {
            "form": form,
            "next": next_url,
            "google_configured": _google_configured(),
            "demo_enabled": getattr(settings, "DIGITWIN_DEMO_ENABLED", True),
            "show_resend": show_resend,
            "resend_email": getattr(form.user, "email", "") if show_resend else "",
        },
    )


@rate_limit_post(scope="auth_signup", limit=6, window_seconds=600)
def signup_view(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated:
        return redirect("dashboard:overview")

    form = EmailSignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.create_user()
        verify_url = _send_verification_email(request, user)
        return render(
            request,
            "accounts/verify_sent.html",
            {
                "email": user.email,
                "dev_verify_url": verify_url if (settings.DEBUG and "console" in settings.EMAIL_BACKEND) else "",
            },
        )

    return render(
        request,
        "accounts/signup.html",
        {"form": form, "google_configured": _google_configured()},
    )


def verify_email_view(request: HttpRequest, token: str) -> HttpResponse:
    try:
        user_id, email = parse_email_verification_token(token)
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect("accounts:login")

    user = User.objects.filter(id=user_id, email__iexact=email).first()
    if not user:
        messages.error(request, "Account not found for this verification link.")
        return redirect("accounts:login")

    if not user.email_verified:
        user.email_verified = True
        user.save(update_fields=["email_verified"])

    login(request, user)
    messages.success(request, f"Email verified! Welcome to DigiTwin, {user.first_name or user.username}.")
    return redirect("dashboard:overview")


@rate_limit_post(scope="auth_resend", limit=5, window_seconds=600)
def resend_verification_view(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        email = (request.POST.get("email") or "").strip().lower()
        user = User.objects.filter(email__iexact=email).first()
        dev_url = ""
        if user and not user.email_verified:
            dev_url = _send_verification_email(request, user)
        return render(
            request,
            "accounts/verify_sent.html",
            {
                "email": email,
                "dev_verify_url": dev_url if (settings.DEBUG and "console" in settings.EMAIL_BACKEND) else "",
            },
        )
    return redirect("accounts:login")


@require_POST
def demo_login_view(request: HttpRequest) -> HttpResponse:
    """1-click recruiter sandbox login into the seeded demo Digital Twin."""
    if not getattr(settings, "DIGITWIN_DEMO_ENABLED", True):
        messages.error(request, "Demo mode is disabled on this instance.")
        return redirect("accounts:login")

    from apps.automations.models import AutomationRule
    from apps.insights.engine import compute_insights
    from apps.reports.models import WeeklyReport
    from apps.reports.services import generate_weekly_report
    from apps.timeline.models import DailySnapshot

    demo_user = User.objects.filter(username="demo").first()
    if not demo_user or not DailySnapshot.objects.filter(owner=demo_user).exists():
        call_command("seed_demo_data", days=120, user="demo")
        demo_user = User.objects.get(username="demo")
        compute_insights(demo_user)

    if not demo_user.email_verified:
        demo_user.email_verified = True
        demo_user.save(update_fields=["email_verified"])

    if not WeeklyReport.objects.filter(owner=demo_user).exists():
        try:
            generate_weekly_report(demo_user)
        except ValueError:
            pass

    if not AutomationRule.objects.filter(owner=demo_user).exists():
        AutomationRule.objects.create(
            owner=demo_user,
            name="Stressed Day Heads-Up",
            description="Alerts when low sleep overlaps with heavy meetings.",
            condition_tree={
                "op": "and",
                "rules": [
                    {"field": "sleep_hours", "cmp": "lt", "value": 6.2},
                    {"field": "meeting_count", "cmp": "gte", "value": 3},
                ],
            },
            action_type=AutomationRule.ActionType.LOG_ALERT,
            cooldown_minutes=720,
        )

    login(request, demo_user)
    messages.info(request, "Exploring the 120-day live demo workspace.")
    return redirect("dashboard:overview")


@require_POST
def logout_view(request: HttpRequest) -> HttpResponse:
    logout(request)
    messages.info(request, "You have been signed out.")
    return redirect("accounts:login")


def google_login_view(request: HttpRequest) -> HttpResponse:
    if not _google_configured():
        return render(
            request,
            "accounts/google_setup.html",
            {"redirect_uri": _google_redirect_uri(request)},
        )

    state = secrets.token_urlsafe(32)
    request.session["google_oauth_state"] = state
    request.session["google_oauth_next"] = _safe_next(request)

    params = urlencode(
        {
            "client_id": settings.GOOGLE_CLIENT_ID,
            "redirect_uri": _google_redirect_uri(request),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "access_type": "online",
            "prompt": "select_account",
        }
    )
    return redirect(f"{GOOGLE_AUTH_URL}?{params}")


def google_callback_view(request: HttpRequest) -> HttpResponse:
    if request.GET.get("error"):
        messages.error(request, f"Google sign-in was cancelled: {request.GET.get('error')}")
        return redirect("accounts:login")

    expected_state = request.session.pop("google_oauth_state", "")
    received_state = request.GET.get("state", "")
    if not expected_state or not received_state or not hmac.compare_digest(expected_state, received_state):
        messages.error(request, "Invalid OAuth state. Please try signing in with Google again.")
        return redirect("accounts:login")

    code = request.GET.get("code", "")
    if not code:
        messages.error(request, "Google did not return an authorization code.")
        return redirect("accounts:login")

    try:
        token_resp = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "redirect_uri": _google_redirect_uri(request),
                "grant_type": "authorization_code",
            },
            timeout=15,
        )
        token_resp.raise_for_status()
        access_token = token_resp.json().get("access_token")
        if not access_token:
            raise ValueError("Missing access_token from Google token response.")

        info_resp = requests.get(
            GOOGLE_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=15,
        )
        info_resp.raise_for_status()
        profile = info_resp.json()
    except Exception as exc:
        messages.error(request, f"Google sign-in failed: {exc}")
        return redirect("accounts:login")

    email = (profile.get("email") or "").strip().lower()
    sub = (profile.get("sub") or "").strip()
    if not email or not profile.get("email_verified"):
        messages.error(request, "Your Google account must have a verified email address.")
        return redirect("accounts:login")

    user = User.objects.filter(google_sub=sub).first() if sub else None
    if not user:
        user = User.objects.filter(email__iexact=email).first()
    if not user:
        user = User.objects.create_user(
            username=_unique_username_from_email(email),
            email=email,
            first_name=profile.get("given_name", ""),
            last_name=profile.get("family_name", ""),
            email_verified=True,
            google_sub=sub,
            avatar_url=profile.get("picture", ""),
        )
        user.set_unusable_password()
        user.save()
    else:
        changed = []
        if sub and not user.google_sub:
            user.google_sub = sub
            changed.append("google_sub")
        if not user.email_verified:
            user.email_verified = True
            changed.append("email_verified")
        if profile.get("picture") and user.avatar_url != profile.get("picture"):
            user.avatar_url = profile["picture"]
            changed.append("avatar_url")
        if changed:
            user.save(update_fields=changed)

    login(request, user)
    next_url = request.session.pop("google_oauth_next", "/")
    if not url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
        next_url = "/"
    return redirect(next_url)

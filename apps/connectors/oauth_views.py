"""OAuth 2.0 connect/callback flows for Google Workspace (Calendar + Gmail) & Spotify."""
from __future__ import annotations

import hmac
import secrets
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from .models import DataSource
from .services import sync_live_source

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_SCOPES = (
    "openid email profile "
    "https://www.googleapis.com/auth/calendar.readonly "
    "https://www.googleapis.com/auth/gmail.readonly"
)

SPOTIFY_AUTH_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
SPOTIFY_SCOPES = "user-read-recently-played"


@login_required
def google_apps_connect(request: HttpRequest) -> HttpResponse:
    if not getattr(settings, "DIGITWIN_GOOGLE_APPS_ENABLED", False):
        messages.info(
            request,
            "Direct Gmail/Calendar OAuth is paused pending Google verification. Use .ICS Calendar & Bank CSV imports for warning-free sync!",
        )
        return redirect("dashboard:sources")
    if not (settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET):
        messages.error(request, "Add GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env first.")
        return redirect("dashboard:sources")

    state = secrets.token_urlsafe(32)
    request.session["gapps_oauth_state"] = state
    redirect_uri = request.build_absolute_uri(reverse("connectors:google_apps_callback"))
    params = urlencode(
        {
            "client_id": settings.GOOGLE_CLIENT_ID,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GOOGLE_SCOPES,
            "state": state,
            "access_type": "offline",
            "prompt": "consent",
        }
    )
    return redirect(f"{GOOGLE_AUTH_URL}?{params}")


@login_required
def google_apps_callback(request: HttpRequest) -> HttpResponse:
    if request.GET.get("error"):
        messages.error(request, f"Google connection cancelled: {request.GET.get('error')}")
        return redirect("dashboard:sources")

    expected = request.session.pop("gapps_oauth_state", "")
    received = request.GET.get("state", "")
    if not expected or not received or not hmac.compare_digest(expected, received):
        messages.error(request, "Invalid OAuth state. Please try connecting Google again.")
        return redirect("dashboard:sources")

    code = request.GET.get("code", "")
    redirect_uri = request.build_absolute_uri(reverse("connectors:google_apps_callback"))
    try:
        tok_resp = requests.post(
            GOOGLE_TOKEN_URL,
            data={
                "code": code,
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            timeout=15,
        )
        tok_resp.raise_for_status()
        tok_data = tok_resp.json()
        access_token = tok_data.get("access_token", "")
        refresh_token = tok_data.get("refresh_token", "")
        if not access_token:
            raise ValueError("Missing access token from Google.")
    except Exception as exc:
        messages.error(request, f"Google token exchange failed: {exc}")
        return redirect("dashboard:sources")

    owner = request.user
    results = []
    for name, ctype in (
        ("Google Calendar (Live)", DataSource.ConnectorType.GOOGLE_CALENDAR),
        ("Gmail Receipts", DataSource.ConnectorType.GMAIL_RECEIPTS),
    ):
        src, _ = DataSource.objects.get_or_create(
            owner=owner,
            name=name,
            defaults={"connector_type": ctype, "auth_mode": DataSource.AuthMode.OAUTH},
        )
        cfg = src.get_config()
        cfg["access_token"] = access_token
        if refresh_token:
            cfg["refresh_token"] = refresh_token
        src.auth_mode = DataSource.AuthMode.OAUTH
        src.set_config(cfg)
        src.save()
        try:
            run = sync_live_source(src)
            results.append(f"{name}: +{run.created_count}")
        except Exception as exc:
            results.append(f"{name}: saved (sync pending — {exc})")

    messages.success(request, "Google apps connected! " + " · ".join(results))
    return redirect("dashboard:sources")


@login_required
def spotify_connect(request: HttpRequest) -> HttpResponse:
    client_id = getattr(settings, "SPOTIFY_CLIENT_ID", "")
    client_secret = getattr(settings, "SPOTIFY_CLIENT_SECRET", "")
    if not (client_id and client_secret):
        messages.error(
            request,
            "Add SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET to .env (https://developer.spotify.com/dashboard).",
        )
        return redirect("dashboard:sources")

    state = secrets.token_urlsafe(32)
    request.session["spotify_oauth_state"] = state
    redirect_uri = getattr(settings, "SPOTIFY_REDIRECT_URI", "") or request.build_absolute_uri(
        reverse("connectors:spotify_callback")
    )
    params = urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": SPOTIFY_SCOPES,
            "state": state,
        }
    )
    return redirect(f"{SPOTIFY_AUTH_URL}?{params}")


@login_required
def spotify_callback(request: HttpRequest) -> HttpResponse:
    if request.GET.get("error"):
        messages.error(request, f"Spotify connection cancelled: {request.GET.get('error')}")
        return redirect("dashboard:sources")

    expected = request.session.pop("spotify_oauth_state", "")
    received = request.GET.get("state", "")
    if not expected or not received or not hmac.compare_digest(expected, received):
        messages.error(request, "Invalid Spotify OAuth state.")
        return redirect("dashboard:sources")

    code = request.GET.get("code", "")
    redirect_uri = getattr(settings, "SPOTIFY_REDIRECT_URI", "") or request.build_absolute_uri(
        reverse("connectors:spotify_callback")
    )
    try:
        tok_resp = requests.post(
            SPOTIFY_TOKEN_URL,
            data={"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri},
            auth=(settings.SPOTIFY_CLIENT_ID, settings.SPOTIFY_CLIENT_SECRET),
            timeout=15,
        )
        tok_resp.raise_for_status()
        tok_data = tok_resp.json()
        access_token = tok_data.get("access_token", "")
        refresh_token = tok_data.get("refresh_token", "")
        if not access_token:
            raise ValueError("Missing access token from Spotify.")
    except Exception as exc:
        messages.error(request, f"Spotify connection failed: {exc}")
        return redirect("dashboard:sources")

    src, _ = DataSource.objects.get_or_create(
        owner=request.user,
        name="Spotify (Live)",
        defaults={"connector_type": DataSource.ConnectorType.SPOTIFY, "auth_mode": DataSource.AuthMode.OAUTH},
    )
    cfg = src.get_config()
    cfg["access_token"] = access_token
    if refresh_token:
        cfg["refresh_token"] = refresh_token
    src.set_config(cfg)
    src.save()

    try:
        run = sync_live_source(src)
        messages.success(request, f"Spotify connected! +{run.created_count} track(s) imported.")
    except Exception as exc:
        messages.warning(request, f"Spotify connected, but initial sync failed: {exc}")
    return redirect("dashboard:sources")

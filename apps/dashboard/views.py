import csv
import json
import secrets

from datetime import datetime, timezone as dt_timezone
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.core.management import call_command
from django.core.paginator import Paginator
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from zoneinfo import ZoneInfo

from apps.automations.engine import evaluate_rule
from apps.automations.models import AutomationRule, RuleExecutionLog
from apps.connectors.adapters.bank_csv import BankCSVConnector
from apps.connectors.adapters.base import NormalizedEvent
from apps.connectors.adapters.browser_history import BrowserHistoryConnector
from apps.connectors.adapters.ics_calendar import ICSCalendarConnector
from apps.connectors.adapters.maps_timeline import GoogleMapsTimelineConnector
from apps.connectors.adapters.youtube_history import YouTubeHistoryConnector
from apps.connectors.models import DataSource
from apps.connectors.services import ingest_normalized_events, sync_live_source
from apps.insights.engine import build_correlation_heatmap_json, compute_insights
from apps.insights.models import Insight
from apps.memory.models import MemoryQueryLog
from apps.memory.retriever import ask_my_twin
from apps.reports.models import WeeklyReport
from apps.reports.services import generate_weekly_report
from apps.timeline.models import DailySnapshot, LifeEvent, Tag
from apps.timeline.services import rebuild_daily_snapshots

from .charts import build_overview_charts
from .selectors import (
    compute_overview_kpis,
    get_active_owner,
    get_filtered_events_queryset,
    get_recent_activity,
    get_recent_runs,
    get_snapshots_df,
    get_sources_overview,
)

PERIOD_CHOICES = [
    ("30", "30D"),
    ("90", "90D"),
    ("120", "120D"),
    ("all", "All"),
]


def _parse_days(raw: str | None) -> tuple[str, int | None]:
    val = (raw or "90").lower()
    if val == "all":
        return "all", None
    if val in {"30", "90", "120"}:
        return val, int(val)
    return "90", 90


def _require_owner_or_login(request: HttpRequest):
    if not request.user.is_authenticated:
        return None
    return request.user


@login_required
def overview(request: HttpRequest) -> HttpResponse:
    owner = request.user

    period_key, days = _parse_days(request.GET.get("days"))
    df = get_snapshots_df(owner, days=days)
    kpis = compute_overview_kpis(owner, days=days)
    charts = build_overview_charts(df)

    context = {
        "nav": "overview",
        "owner": owner,
        "period_key": period_key,
        "period_choices": PERIOD_CHOICES,
        "kpis": kpis,
        "charts": charts,
        "recent_activity": get_recent_activity(owner, limit=7),
        "connected_sources": get_sources_overview(owner)[:5],
        "source_total": DataSource.objects.filter(owner=owner).count(),
        "quick_event_types": [
            ("expense", "Expense (₹)"),
            ("sleep", "Sleep (hours)"),
            ("note", "Quick Note"),
            ("meeting", "Meeting (mins)"),
            ("commit", "Coding Session"),
        ],
    }
    if request.headers.get("HX-Request") == "true":
        return render(request, "dashboard/partials/overview_content.html", context)
    return render(request, "dashboard/overview.html", context)


@login_required
def timeline(request: HttpRequest) -> HttpResponse:
    owner = request.user

    qs = get_filtered_events_queryset(owner, request.GET)
    paginator = Paginator(qs, 25)
    page_obj = paginator.get_page(request.GET.get("page", 1))

    context = {
        "nav": "timeline",
        "owner": owner,
        "page_obj": page_obj,
        "total_matching": paginator.count,
        "event_types": LifeEvent.EventType.choices,
        "sources": DataSource.objects.filter(owner=owner).order_by("name"),
        "tags": Tag.objects.order_by("name"),
        "filters": {
            "q": request.GET.get("q", ""),
            "type": request.GET.get("type", ""),
            "source": request.GET.get("source", ""),
            "tag": request.GET.get("tag", ""),
            "from": request.GET.get("from", ""),
            "to": request.GET.get("to", ""),
        },
        "query_string": request.GET.urlencode(),
    }
    if request.headers.get("HX-Request") == "true":
        return render(request, "dashboard/partials/events_table.html", context)
    return render(request, "dashboard/timeline.html", context)


@login_required
def event_detail(request: HttpRequest, event_id) -> HttpResponse:
    owner = request.user

    event = get_object_or_404(
        LifeEvent.objects.select_related("source").prefetch_related("tags"),
        id=event_id,
        owner=owner,
    )
    context = {
        "nav": "timeline",
        "owner": owner,
        "event": event,
        "metadata_pretty": json.dumps(event.metadata, indent=2, default=str),
        "raw_pretty": json.dumps(event.raw_payload, indent=2, default=str),
    }
    return render(request, "dashboard/event_detail.html", context)


@login_required
def export_events_csv(request: HttpRequest) -> HttpResponse:
    owner = request.user

    qs = get_filtered_events_queryset(owner, request.GET)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="digitwin_events.csv"'

    writer = csv.writer(response)
    writer.writerow(
        ["local_date", "occurred_at", "event_type", "source", "title", "numeric_value", "unit", "tags", "summary"]
    )
    for ev in qs.iterator(chunk_size=500):
        tag_list = ", ".join(t.slug for t in ev.tags.all())
        writer.writerow(
            [
                ev.local_date.isoformat(),
                ev.occurred_at.isoformat(),
                ev.event_type,
                ev.source.name,
                ev.title,
                ev.numeric_value if ev.numeric_value is not None else "",
                ev.unit,
                tag_list,
                ev.summary,
            ]
        )
    return response


@login_required
def sources_view(request: HttpRequest) -> HttpResponse:
    owner = request.user

    if request.method == "POST":
        action = (request.POST.get("action") or "import_csv").strip()

        if action == "import_ics":
            upload = request.FILES.get("ics_file")
            source_name = (request.POST.get("source_name") or "Calendar (.ics)").strip()
            if not upload:
                messages.error(request, "Please select an .ics file to import.")
                return redirect("dashboard:sources")
            try:
                content = upload.read().decode("utf-8-sig")
            except UnicodeDecodeError:
                messages.error(request, "Could not decode .ics file as UTF-8.")
                return redirect("dashboard:sources")
            source, _ = DataSource.objects.get_or_create(
                owner=owner,
                name=source_name,
                defaults={
                    "connector_type": DataSource.ConnectorType.CALENDAR,
                    "auth_mode": DataSource.AuthMode.NONE,
                },
            )
            events, errors = ICSCalendarConnector(source).parse(content)
            run = ingest_normalized_events(source, events, errors)
            messages.success(
                request,
                f"Calendar import ({run.status}): +{run.created_count} event(s), "
                f"{run.skipped_count} duplicate(s) skipped, {run.error_count} error(s).",
            )
            return redirect("dashboard:sources")

        if action == "connect_github":
            gh_user = (request.POST.get("github_username") or "").strip()
            gh_token = (request.POST.get("github_token") or "").strip()
            if not gh_user:
                messages.error(request, "GitHub username is required.")
                return redirect("dashboard:sources")
            source, _ = DataSource.objects.get_or_create(
                owner=owner,
                name=f"GitHub ({gh_user})",
                defaults={
                    "connector_type": DataSource.ConnectorType.GITHUB,
                    "auth_mode": DataSource.AuthMode.API_KEY if gh_token else DataSource.AuthMode.NONE,
                },
            )
            cfg = source.get_config()
            cfg["username"] = gh_user
            if gh_token:
                cfg["token"] = gh_token
                source.auth_mode = DataSource.AuthMode.API_KEY
            source.set_config(cfg)
            source.save()
            try:
                run = sync_live_source(source)
                messages.success(
                    request,
                    f"GitHub @{gh_user} synced: +{run.created_count} created, {run.skipped_count} skipped.",
                )
            except Exception as exc:
                messages.warning(request, f"GitHub source saved, but live sync failed: {exc}")
            return redirect("dashboard:sources")

        if action == "create_webhook":
            name = (request.POST.get("webhook_name") or "Custom Webhook").strip()
            secret = secrets.token_hex(24)
            source, created = DataSource.objects.get_or_create(
                owner=owner,
                name=name,
                defaults={
                    "connector_type": DataSource.ConnectorType.WEBHOOK,
                    "auth_mode": DataSource.AuthMode.HMAC,
                },
            )
            cfg = source.get_config()
            cfg["webhook_secret"] = secret
            source.auth_mode = DataSource.AuthMode.HMAC
            source.set_config(cfg)
            source.save()
            messages.success(
                request,
                f"Webhook '{source.name}' {'created' if created else 'secret rotated'}! "
                f"Endpoint: /api/v1/ingest/webhook/{source.id}/ · Secret (copy now): {secret}",
            )
            return redirect("dashboard:sources")

        if action == "connect_wakatime":
            api_key = (request.POST.get("wakatime_api_key") or "").strip()
            if not api_key:
                messages.error(request, "WakaTime API key is required.")
                return redirect("dashboard:sources")
            source, _ = DataSource.objects.get_or_create(
                owner=owner,
                name="WakaTime (Live)",
                defaults={"connector_type": DataSource.ConnectorType.WAKATIME, "auth_mode": DataSource.AuthMode.API_KEY},
            )
            cfg = source.get_config()
            cfg["api_key"] = api_key
            source.auth_mode = DataSource.AuthMode.API_KEY
            source.set_config(cfg)
            source.save()
            try:
                run = sync_live_source(source)
                messages.success(request, f"WakaTime synced: +{run.created_count} day(s) added, {run.skipped_count} skipped.")
            except Exception as exc:
                messages.warning(request, f"WakaTime key saved, sync failed: {exc}")
            return redirect("dashboard:sources")

        if action == "import_browser_history":
            upload = request.FILES.get("history_file")
            if not upload:
                messages.error(request, "Please select a Chrome/Edge History JSON or SQLite file.")
                return redirect("dashboard:sources")
            source, _ = DataSource.objects.get_or_create(
                owner=owner,
                name="Browser History",
                defaults={"connector_type": DataSource.ConnectorType.BROWSER_HISTORY, "auth_mode": DataSource.AuthMode.NONE},
            )
            try:
                events, errors = BrowserHistoryConnector(source).parse(upload.read())
                run = ingest_normalized_events(source, events, errors)
                messages.success(request, f"Browser history imported: +{run.created_count} visit(s), {run.skipped_count} skipped.")
            except Exception as exc:
                messages.error(request, f"Could not parse browser history file: {exc}")
            return redirect("dashboard:sources")

        if action == "import_maps":
            upload = request.FILES.get("maps_file")
            if not upload:
                messages.error(request, "Please select a Google Maps Timeline JSON file.")
                return redirect("dashboard:sources")
            source, _ = DataSource.objects.get_or_create(
                owner=owner,
                name="Google Maps Timeline",
                defaults={"connector_type": DataSource.ConnectorType.GOOGLE_MAPS, "auth_mode": DataSource.AuthMode.NONE},
            )
            try:
                events, errors = GoogleMapsTimelineConnector(source).parse(upload.read().decode("utf-8-sig"))
                run = ingest_normalized_events(source, events, errors)
                messages.success(request, f"Google Maps imported: +{run.created_count} place(s)/trip(s), {run.skipped_count} skipped.")
            except Exception as exc:
                messages.error(request, f"Could not parse Maps Timeline JSON: {exc}")
            return redirect("dashboard:sources")

        if action == "import_youtube":
            upload = request.FILES.get("youtube_file")
            if not upload:
                messages.error(request, "Please select a YouTube watch-history.json file.")
                return redirect("dashboard:sources")
            source, _ = DataSource.objects.get_or_create(
                owner=owner,
                name="YouTube History",
                defaults={"connector_type": DataSource.ConnectorType.YOUTUBE_HISTORY, "auth_mode": DataSource.AuthMode.NONE},
            )
            try:
                events, errors = YouTubeHistoryConnector(source).parse(upload.read().decode("utf-8-sig"))
                run = ingest_normalized_events(source, events, errors)
                messages.success(request, f"YouTube history imported: +{run.created_count} video(s), {run.skipped_count} skipped.")
            except Exception as exc:
                messages.error(request, f"Could not parse YouTube JSON: {exc}")
            return redirect("dashboard:sources")

        if action == "sync_source":
            source_id = request.POST.get("source_id")
            source = get_object_or_404(DataSource, id=source_id, owner=owner)
            try:
                run = sync_live_source(source)
                messages.success(
                    request,
                    f"Synced '{source.name}': +{run.created_count} created, {run.skipped_count} skipped.",
                )
            except Exception as exc:
                messages.error(request, f"Sync failed for '{source.name}': {exc}")
            return redirect("dashboard:sources")

        # Default action: Bank CSV import
        upload = request.FILES.get("csv_file")
        source_name = (request.POST.get("source_name") or "Primary Bank CSV").strip()
        currency = (request.POST.get("currency") or "INR").strip().upper()

        if not upload:
            messages.error(request, "Please select a .csv file to import.")
            return redirect("dashboard:sources")

        try:
            content = upload.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            messages.error(request, "Could not decode CSV file as UTF-8.")
            return redirect("dashboard:sources")

        source, created = DataSource.objects.get_or_create(
            owner=owner,
            name=source_name,
            defaults={
                "connector_type": DataSource.ConnectorType.BANK_CSV,
                "auth_mode": DataSource.AuthMode.NONE,
            },
        )
        if created:
            source.set_config({"currency": currency})
            source.save(update_fields=["encrypted_config"])

        connector = BankCSVConnector(source)
        events, errors = connector.parse(content)
        run = ingest_normalized_events(source, events, errors)

        if run.error_count:
            messages.warning(
                request,
                f"Import finished ({run.status}): +{run.created_count} created, "
                f"{run.skipped_count} duplicates skipped, {run.error_count} error(s).",
            )
        else:
            messages.success(
                request,
                f"Import complete: +{run.created_count} new event(s) added, "
                f"{run.skipped_count} duplicate(s) skipped.",
            )
        return redirect("dashboard:sources")

    from cryptography.fernet import InvalidToken

    sources = get_sources_overview(owner)
    for src in sources:
        src.key_mismatch = False
        try:
            cfg = src.get_config()
        except InvalidToken:
            cfg = {}
            src.key_mismatch = True
        src.can_live_sync = bool(
            (src.connector_type == DataSource.ConnectorType.GITHUB and cfg.get("username"))
            or (src.connector_type == DataSource.ConnectorType.CALENDAR and cfg.get("ics_url"))
            or (src.connector_type in {DataSource.ConnectorType.GOOGLE_CALENDAR, DataSource.ConnectorType.GMAIL_RECEIPTS, DataSource.ConnectorType.SPOTIFY} and (cfg.get("refresh_token") or cfg.get("access_token")))
            or (src.connector_type == DataSource.ConnectorType.WAKATIME and cfg.get("api_key"))
        )
        src.webhook_path = f"/api/v1/ingest/webhook/{src.id}/" if src.connector_type == DataSource.ConnectorType.WEBHOOK else ""

    context = {
        "nav": "sources",
        "owner": owner,
        "sources": sources,
        "recent_runs": get_recent_runs(owner),
        "google_configured": bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET),
        "google_apps_enabled": getattr(settings, "DIGITWIN_GOOGLE_APPS_ENABLED", False),
        "spotify_configured": bool(getattr(settings, "SPOTIFY_CLIENT_ID", "") and getattr(settings, "SPOTIFY_CLIENT_SECRET", "")),
    }
    return render(request, "dashboard/sources.html", context)


@login_required
def quick_add_event_view(request: HttpRequest) -> HttpResponse:
    """Allow users to log a single activity in seconds directly from the dashboard."""
    if request.method != "POST":
        return redirect("dashboard:overview")

    owner = request.user
    event_type = (request.POST.get("event_type") or "note").strip()
    valid_types = {c[0] for c in LifeEvent.EventType.choices}
    if event_type not in valid_types:
        event_type = "note"

    title = (request.POST.get("title") or "").strip()
    if not title:
        messages.error(request, "Please enter a title for your activity.")
        return redirect(request.META.get("HTTP_REFERER") or "dashboard:overview")

    raw_val = (request.POST.get("numeric_value") or "").strip()
    numeric_value = None
    unit = ""
    tags = ["manual"]
    duration_seconds = None
    if raw_val:
        try:
            numeric_value = Decimal(raw_val).quantize(Decimal("0.01"))
        except InvalidOperation:
            messages.error(request, "Value must be a valid number.")
            return redirect(request.META.get("HTTP_REFERER") or "dashboard:overview")
        if event_type == "expense":
            unit = "INR"
            if any(k in title.lower() for k in ("swiggy", "zomato", "uber eats", "food", "biryani")):
                tags.append("food-delivery")
        elif event_type == "sleep":
            unit = "hours"
            duration_seconds = int(float(numeric_value) * 3600)
        elif event_type == "meeting":
            unit = "mins"
            duration_seconds = int(float(numeric_value) * 60)

    raw_date = (request.POST.get("local_date") or "").strip()
    owner_tz = ZoneInfo(owner.timezone)
    if raw_date:
        try:
            d = datetime.strptime(raw_date, "%Y-%m-%d")
            now_local = timezone.now().astimezone(owner_tz)
            occurred_at = d.replace(hour=now_local.hour, minute=now_local.minute, tzinfo=owner_tz).astimezone(dt_timezone.utc)
        except ValueError:
            occurred_at = timezone.now()
    else:
        occurred_at = timezone.now()

    source, _ = DataSource.objects.get_or_create(
        owner=owner,
        name="Manual Check-In",
        defaults={
            "connector_type": DataSource.ConnectorType.WEBHOOK,
            "auth_mode": DataSource.AuthMode.NONE,
        },
    )
    ev = NormalizedEvent(
        fingerprint=f"manual:{owner.id}:{occurred_at.isoformat()}:{title}",
        event_type=event_type,
        occurred_at=occurred_at,
        title=title[:255],
        summary=(request.POST.get("summary") or f"Logged manually from Overview").strip(),
        duration_seconds=duration_seconds,
        numeric_value=numeric_value,
        unit=unit,
        tags=tags,
        raw_payload={"source": "quick_add", "title": title, "value": raw_val},
    )
    ingest_normalized_events(source, [ev])
    messages.success(request, f"Logged '{title}' to your timeline.")
    return redirect(request.META.get("HTTP_REFERER") or "dashboard:overview")


@login_required
def insights_view(request: HttpRequest) -> HttpResponse:
    owner = request.user

    status_filter = (request.GET.get("status") or "active").strip()
    type_filter = (request.GET.get("type") or "").strip()

    qs = Insight.objects.filter(owner=owner)
    if status_filter == "active":
        qs = qs.filter(status__in=[Insight.Status.ACTIVE, Insight.Status.BOOKMARKED])
    elif status_filter in {Insight.Status.BOOKMARKED, Insight.Status.DISMISSED}:
        qs = qs.filter(status=status_filter)

    if type_filter in {c[0] for c in Insight.InsightType.choices}:
        qs = qs.filter(insight_type=type_filter)

    counts = {
        "active": Insight.objects.filter(owner=owner, status__in=[Insight.Status.ACTIVE, Insight.Status.BOOKMARKED]).count(),
        "bookmarked": Insight.objects.filter(owner=owner, status=Insight.Status.BOOKMARKED).count(),
        "dismissed": Insight.objects.filter(owner=owner, status=Insight.Status.DISMISSED).count(),
    }

    context = {
        "nav": "insights",
        "owner": owner,
        "insights": list(qs.order_by("-status", "-effect_size")),
        "counts": counts,
        "status_filter": status_filter,
        "type_filter": type_filter,
        "heatmap_json": build_correlation_heatmap_json(owner),
    }
    return render(request, "dashboard/insights.html", context)


@login_required
def insights_recompute(request: HttpRequest) -> HttpResponse:
    owner = request.user
    if request.method != "POST":
        return redirect("dashboard:insights")

    result = compute_insights(owner)
    messages.success(
        request,
        f"Insights updated: +{result['created']} new, {result['updated']} refreshed "
        f"({result['correlations']} correlations, {result['thresholds']} thresholds, {result['anomalies']} anomalies).",
    )
    return redirect("dashboard:insights")


@login_required
def insight_update_status(request: HttpRequest, insight_id) -> HttpResponse:
    owner = request.user
    if request.method != "POST":
        return redirect("dashboard:insights")

    insight = get_object_or_404(Insight, id=insight_id, owner=owner)
    new_status = (request.POST.get("status") or "").strip()
    if new_status in {c[0] for c in Insight.Status.choices}:
        insight.status = new_status
        insight.save(update_fields=["status", "updated_at"])
    return redirect(request.META.get("HTTP_REFERER") or "dashboard:insights")


@login_required
def memory_view(request: HttpRequest) -> HttpResponse:
    owner = request.user

    result = None
    question = ""
    if request.method == "POST":
        question = (request.POST.get("question") or "").strip()
        if question:
            result = ask_my_twin(owner, question, top_k=8)
    elif request.GET.get("q"):
        question = request.GET.get("q", "").strip()
        if question:
            result = ask_my_twin(owner, question, top_k=8)

    suggested = [
        "When did I spend the most on food delivery?",
        "What hurts my sleep the most?",
        "Show my deep work GitHub commit days",
        "Summarize my unusual spending spikes",
    ]
    context = {
        "nav": "memory",
        "owner": owner,
        "question": question,
        "result": result,
        "suggested": suggested,
        "recent_queries": list(MemoryQueryLog.objects.filter(owner=owner)[:8]),
        "llm_provider": settings.DIGITWIN_LLM_PROVIDER,
    }
    return render(request, "dashboard/memory.html", context)


@login_required
def reports_view(request: HttpRequest) -> HttpResponse:
    owner = request.user

    if request.method == "POST":
        try:
            report = generate_weekly_report(owner)
            messages.success(
                request,
                f"Generated report for {report.week_start:%b %d} – {report.week_end:%b %d, %Y}.",
            )
        except ValueError as exc:
            messages.error(request, str(exc))
        return redirect("dashboard:reports")

    tone = (request.GET.get("tone") or getattr(owner, "preferred_report_tone", "roast")).lower()
    if tone not in {"briefing", "roast"}:
        tone = "roast"

    context = {
        "nav": "reports",
        "owner": owner,
        "tone": tone,
        "reports": list(WeeklyReport.objects.filter(owner=owner)[:12]),
    }
    return render(request, "dashboard/reports.html", context)


@login_required
def automations_view(request: HttpRequest) -> HttpResponse:
    owner = request.user

    latest_snap = DailySnapshot.objects.filter(owner=owner).order_by("-day").first()

    if request.method == "POST":
        action = (request.POST.get("action") or "create").strip()

        if action == "create":
            name = (request.POST.get("name") or "").strip()
            raw_tree = (request.POST.get("condition_tree") or "").strip()
            action_type = (request.POST.get("action_type") or AutomationRule.ActionType.LOG_ALERT).strip()
            target_val = (request.POST.get("action_target") or "").strip()
            try:
                cooldown = max(0, int(request.POST.get("cooldown_minutes") or 720))
                tree = json.loads(raw_tree)
            except (ValueError, json.JSONDecodeError) as exc:
                messages.error(request, f"Invalid JSON condition tree or cooldown: {exc}")
                return redirect("dashboard:automations")
            if not name:
                messages.error(request, "Rule name is required.")
                return redirect("dashboard:automations")

            action_config = {}
            if action_type == AutomationRule.ActionType.DISCORD_WEBHOOK and target_val:
                action_config["webhook_url"] = target_val
            elif action_type == AutomationRule.ActionType.EMAIL and target_val:
                action_config["to_email"] = target_val

            AutomationRule.objects.create(
                owner=owner,
                name=name,
                description=(request.POST.get("description") or "").strip(),
                condition_tree=tree,
                action_type=action_type,
                action_config=action_config,
                cooldown_minutes=cooldown,
            )
            messages.success(request, f"Rule '{name}' created.")
            return redirect("dashboard:automations")

        rule = get_object_or_404(AutomationRule, id=request.POST.get("rule_id"), owner=owner)
        if action == "toggle":
            rule.is_active = not rule.is_active
            rule.save(update_fields=["is_active", "updated_at"])
            messages.info(request, f"Rule '{rule.name}' {'activated' if rule.is_active else 'paused'}.")
        elif action in {"dry_run", "run"}:
            if not latest_snap:
                messages.error(request, "No DailySnapshot available to evaluate against.")
            else:
                log = evaluate_rule(rule, latest_snap, dry_run=(action == "dry_run"))
                messages.success(request, f"[{log.status.upper()}] {rule.name}: {log.message}")
        elif action == "delete":
            rule.delete()
            messages.info(request, "Rule deleted.")
        return redirect("dashboard:automations")

    rules = list(AutomationRule.objects.filter(owner=owner))
    for r in rules:
        r.tree_pretty = json.dumps(r.condition_tree, indent=2)

    default_tree = json.dumps(
        {
            "op": "and",
            "rules": [
                {"field": "sleep_hours", "cmp": "lt", "value": 6.2},
                {"field": "meeting_count", "cmp": "gte", "value": 3},
            ],
        },
        indent=2,
    )
    context = {
        "nav": "automations",
        "owner": owner,
        "rules": rules,
        "executions": list(RuleExecutionLog.objects.filter(rule__owner=owner).select_related("rule")[:20]),
        "latest_snap": latest_snap,
        "default_tree": default_tree,
        "action_types": AutomationRule.ActionType.choices,
    }
    return render(request, "dashboard/automations.html", context)


COMMON_TIMEZONES = [
    "Asia/Kolkata",
    "UTC",
    "America/New_York",
    "America/Los_Angeles",
    "Europe/London",
    "Europe/Berlin",
    "Asia/Singapore",
    "Asia/Tokyo",
]


@login_required
def load_sample_data_view(request: HttpRequest) -> HttpResponse:
    """1-click onboarding action loading 120 demo days into the signed-in account."""
    if request.method != "POST":
        return redirect("dashboard:overview")
    owner = request.user
    call_command("seed_demo_data", days=120, user=owner.username)
    compute_insights(owner)
    try:
        generate_weekly_report(owner)
    except ValueError:
        pass
    messages.success(request, "Loaded 120 days of sample data and computed your first insights & report!")
    return redirect("dashboard:overview")


@login_required
def settings_view(request: HttpRequest) -> HttpResponse:
    owner = request.user
    if request.method == "POST":
        action = (request.POST.get("action") or "update_profile").strip()

        if action == "update_profile":
            owner.first_name = (request.POST.get("first_name") or "").strip()[:80]
            tz = (request.POST.get("timezone") or owner.timezone).strip()
            tone = (request.POST.get("preferred_report_tone") or owner.preferred_report_tone).strip()
            if tz in COMMON_TIMEZONES:
                owner.timezone = tz
            if tone in {"briefing", "roast"}:
                owner.preferred_report_tone = tone
            owner.save(update_fields=["first_name", "timezone", "preferred_report_tone"])
            messages.success(request, "Preferences saved.")
            return redirect("dashboard:settings")

        if action == "wipe_source":
            source = get_object_or_404(DataSource, id=request.POST.get("source_id"), owner=owner)
            src_name = source.name
            touched = list(
                LifeEvent.objects.filter(owner=owner, source=source).values_list("local_date", flat=True).distinct()
            )
            source.delete()
            DailySnapshot.objects.filter(owner=owner, day__in=touched).delete()
            rebuild_daily_snapshots(owner, days=touched)
            messages.info(request, f"Deleted source '{src_name}' and rebuilt affected snapshots.")
            return redirect("dashboard:settings")

        if action == "delete_account":
            confirm = (request.POST.get("confirm_delete") or "").strip()
            if confirm != "DELETE":
                messages.error(request, "Type DELETE in uppercase to confirm account deletion.")
                return redirect("dashboard:settings")
            if owner.username == "demo":
                messages.error(request, "The shared demo sandbox account cannot be deleted from the UI.")
                return redirect("dashboard:settings")
            logout(request)
            owner.delete()
            messages.info(request, "Your account and all personal data have been permanently deleted.")
            return redirect("accounts:login")

    context = {
        "nav": "settings",
        "owner": owner,
        "timezones": COMMON_TIMEZONES,
        "sources": get_sources_overview(owner),
        "event_count": LifeEvent.objects.filter(owner=owner).count(),
        "snapshot_count": DailySnapshot.objects.filter(owner=owner).count(),
        "insight_count": Insight.objects.filter(owner=owner).count(),
    }
    return render(request, "dashboard/settings.html", context)


@login_required
def export_all_data_json(request: HttpRequest) -> HttpResponse:
    """GDPR-style full portable JSON export of the signed-in user's Digital Twin."""
    owner = request.user
    payload = {
        "profile": {
            "username": owner.username,
            "email": owner.email,
            "first_name": owner.first_name,
            "timezone": owner.timezone,
            "preferred_report_tone": owner.preferred_report_tone,
            "email_verified": owner.email_verified,
        },
        "sources": [
            {
                "id": str(s.id),
                "name": s.name,
                "connector_type": s.connector_type,
                "auth_mode": s.auth_mode,
                "last_synced_at": s.last_synced_at.isoformat() if s.last_synced_at else None,
            }
            for s in DataSource.objects.filter(owner=owner)
        ],
        "events": [
            {
                "id": str(e.id),
                "source_id": str(e.source_id),
                "event_type": e.event_type,
                "occurred_at": e.occurred_at.isoformat(),
                "local_date": e.local_date.isoformat(),
                "numeric_value": str(e.numeric_value) if e.numeric_value is not None else None,
                "unit": e.unit,
                "title": e.title,
                "summary": e.summary,
                "metadata": e.metadata,
                "tags": [t.slug for t in e.tags.all()],
            }
            for e in LifeEvent.objects.filter(owner=owner).prefetch_related("tags")[:5000]
        ],
        "daily_snapshots": [
            {
                "day": s.day.isoformat(),
                "sleep_hours": s.sleep_hours,
                "total_spend": str(s.total_spend),
                "food_delivery_spend": str(s.food_delivery_spend),
                "meeting_count": s.meeting_count,
                "meeting_hours": s.meeting_hours,
                "commit_count": s.commit_count,
                "tracks_played": s.tracks_played,
                "late_night_browse_mins": s.late_night_browse_mins,
            }
            for s in DailySnapshot.objects.filter(owner=owner).order_by("day")
        ],
        "insights": [
            {
                "type": i.insight_type,
                "strength": i.strength,
                "status": i.status,
                "headline": i.headline,
                "explanation": i.explanation,
                "correlation_r": i.correlation_r,
                "p_value": i.p_value,
                "sample_size": i.sample_size,
            }
            for i in Insight.objects.filter(owner=owner)
        ],
        "weekly_reports": [
            {
                "week_start": r.week_start.isoformat(),
                "week_end": r.week_end.isoformat(),
                "briefing_text": r.briefing_text,
                "roast_text": r.roast_text,
            }
            for r in WeeklyReport.objects.filter(owner=owner)
        ],
        "automation_rules": [
            {
                "name": r.name,
                "condition_tree": r.condition_tree,
                "action_type": r.action_type,
                "is_active": r.is_active,
            }
            for r in AutomationRule.objects.filter(owner=owner)
        ],
    }
    response = HttpResponse(
        json.dumps(payload, indent=2, default=str),
        content_type="application/json; charset=utf-8",
    )
    response["Content-Disposition"] = 'attachment; filename="digitwin_full_export.json"'
    return response





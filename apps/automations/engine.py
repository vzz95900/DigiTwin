"""Safe declarative JSON rule tree evaluator & action dispatcher (ZERO eval())."""
from __future__ import annotations

import operator
from datetime import timedelta
from typing import Any

import requests
from django.core.mail import send_mail
from django.utils import timezone

from apps.timeline.models import DailySnapshot

from .models import AutomationRule, RuleExecutionLog

ALLOWED_FIELDS = {
    "sleep_hours",
    "total_spend",
    "food_delivery_spend",
    "meeting_count",
    "meeting_hours",
    "commit_count",
    "tracks_played",
    "late_night_browse_mins",
}

COMPARATORS = {
    "lt": operator.lt,
    "lte": operator.le,
    "gt": operator.gt,
    "gte": operator.ge,
    "eq": operator.eq,
    "neq": operator.ne,
}


def snapshot_to_context(snap: DailySnapshot) -> dict[str, Any]:
    return {
        "day": snap.day.isoformat(),
        "sleep_hours": float(snap.sleep_hours) if snap.sleep_hours is not None else 0.0,
        "total_spend": float(snap.total_spend),
        "food_delivery_spend": float(snap.food_delivery_spend),
        "meeting_count": int(snap.meeting_count),
        "meeting_hours": float(snap.meeting_hours),
        "commit_count": int(snap.commit_count),
        "tracks_played": int(snap.tracks_played),
        "late_night_browse_mins": int(snap.late_night_browse_mins),
    }


def evaluate_condition(node: dict[str, Any], context: dict[str, Any]) -> bool:
    """Recursively evaluate a declarative condition tree safely."""
    if not isinstance(node, dict):
        return False

    if "op" in node:
        op = str(node["op"]).lower()
        sub_rules = node.get("rules") or []
        if not isinstance(sub_rules, list) or not sub_rules:
            return False
        results = [evaluate_condition(child, context) for child in sub_rules]
        if op == "and":
            return all(results)
        if op == "or":
            return any(results)
        return False

    field = str(node.get("field") or "")
    cmp_name = str(node.get("cmp") or "")
    target = node.get("value")
    if field not in ALLOWED_FIELDS or cmp_name not in COMPARATORS:
        return False
    actual = context.get(field)
    if actual is None:
        return False
    try:
        return bool(COMPARATORS[cmp_name](float(actual), float(target)))
    except (TypeError, ValueError):
        return False


def _dispatch_action(rule: AutomationRule, context: dict[str, Any]) -> str:
    msg = (
        f"[DigiTwin Alert] Rule '{rule.name}' triggered for {context.get('day')}: "
        f"sleep={context.get('sleep_hours')}h, meetings={context.get('meeting_count')}, "
        f"food_delivery=₹{context.get('food_delivery_spend'):.0f}, late_browse={context.get('late_night_browse_mins')}m."
    )
    if rule.action_type == AutomationRule.ActionType.DISCORD_WEBHOOK:
        url = (rule.action_config.get("webhook_url") or "").strip()
        if not url:
            raise ValueError("Missing 'webhook_url' in action_config.")
        resp = requests.post(url, json={"content": msg}, timeout=10)
        resp.raise_for_status()
        return f"Sent Discord webhook ({resp.status_code})."
    if rule.action_type == AutomationRule.ActionType.EMAIL:
        to_email = (rule.action_config.get("to_email") or rule.owner.email or "demo@digitwin.local").strip()
        send_mail(
            subject=f"DigiTwin Alert: {rule.name}",
            message=msg,
            from_email="digitwin@localhost",
            recipient_list=[to_email],
            fail_silently=False,
        )
        return f"Queued email alert to {to_email}."
    return msg


def evaluate_rule(
    rule: AutomationRule,
    snapshot: DailySnapshot,
    *,
    dry_run: bool = False,
) -> RuleExecutionLog:
    context = snapshot_to_context(snapshot)
    matched = evaluate_condition(rule.condition_tree, context)

    if dry_run:
        return RuleExecutionLog.objects.create(
            rule=rule,
            snapshot_day=snapshot.day,
            matched=matched,
            status=RuleExecutionLog.Status.DRY_RUN,
            context_snapshot=context,
            message="Dry run matched condition!" if matched else "Dry run did not match.",
        )

    if not matched:
        return RuleExecutionLog.objects.create(
            rule=rule,
            snapshot_day=snapshot.day,
            matched=False,
            status=RuleExecutionLog.Status.NOT_MATCHED,
            context_snapshot=context,
            message="Condition evaluated to False.",
        )

    now = timezone.now()
    if rule.last_triggered_at and now - rule.last_triggered_at < timedelta(minutes=rule.cooldown_minutes):
        return RuleExecutionLog.objects.create(
            rule=rule,
            snapshot_day=snapshot.day,
            matched=True,
            status=RuleExecutionLog.Status.SKIPPED_COOLDOWN,
            context_snapshot=context,
            message=f"Matched, skipped due to {rule.cooldown_minutes}m cooldown.",
        )

    try:
        outcome = _dispatch_action(rule, context)
        rule.last_triggered_at = now
        rule.save(update_fields=["last_triggered_at", "updated_at"])
        status = RuleExecutionLog.Status.TRIGGERED
    except Exception as exc:
        outcome = f"Action failed: {exc}"
        status = RuleExecutionLog.Status.ERROR

    return RuleExecutionLog.objects.create(
        rule=rule,
        snapshot_day=snapshot.day,
        matched=True,
        status=status,
        context_snapshot=context,
        message=outcome,
    )

from django.conf import settings
from django.db import models

from apps.core.models import TimeStampedUUIDModel


class AutomationRule(TimeStampedUUIDModel):
    """Safe, declarative JSON rule (never uses eval/exec)."""

    class ActionType(models.TextChoices):
        LOG_ALERT = "log_alert", "Log Alert Only"
        DISCORD_WEBHOOK = "discord_webhook", "Discord Webhook"
        EMAIL = "email", "Email Notification"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="automation_rules",
    )
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=255, blank=True, default="")
    condition_tree = models.JSONField(
        help_text='Declarative JSON tree, e.g. {"op": "and", "rules": [{"field": "sleep_hours", "cmp": "lt", "value": 6}]}'
    )
    action_type = models.CharField(max_length=24, choices=ActionType.choices, default=ActionType.LOG_ALERT)
    action_config = models.JSONField(default=dict, blank=True)
    cooldown_minutes = models.PositiveIntegerField(default=720)
    is_active = models.BooleanField(default=True)
    last_triggered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "digitwin_automation_rules"
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} ({'active' if self.is_active else 'paused'})"


class RuleExecutionLog(TimeStampedUUIDModel):
    class Status(models.TextChoices):
        TRIGGERED = "triggered", "Triggered"
        DRY_RUN = "dry_run", "Dry Run"
        SKIPPED_COOLDOWN = "skipped_cooldown", "Cooldown Active"
        NOT_MATCHED = "not_matched", "Not Matched"
        ERROR = "error", "Error"

    rule = models.ForeignKey(
        AutomationRule,
        on_delete=models.CASCADE,
        related_name="executions",
    )
    snapshot_day = models.DateField(null=True, blank=True)
    matched = models.BooleanField(default=False)
    status = models.CharField(max_length=24, choices=Status.choices)
    context_snapshot = models.JSONField(default=dict, blank=True)
    message = models.TextField(blank=True, default="")
    executed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "digitwin_rule_executions"
        ordering = ["-executed_at"]

    def __str__(self) -> str:
        return f"{self.rule.name} — {self.status}"

from django.contrib import admin

from .models import AutomationRule, RuleExecutionLog


@admin.register(AutomationRule)
class AutomationRuleAdmin(admin.ModelAdmin):
    list_display = ("name", "action_type", "cooldown_minutes", "is_active", "last_triggered_at")
    list_filter = ("action_type", "is_active")
    search_fields = ("name", "description")


@admin.register(RuleExecutionLog)
class RuleExecutionLogAdmin(admin.ModelAdmin):
    list_display = ("rule", "snapshot_day", "matched", "status", "executed_at")
    list_filter = ("status", "matched", "rule")
    readonly_fields = ("id", "executed_at", "created_at", "updated_at")

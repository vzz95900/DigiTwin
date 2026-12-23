from django.contrib import admin

from .models import WeeklyReport


@admin.register(WeeklyReport)
class WeeklyReportAdmin(admin.ModelAdmin):
    list_display = ("owner", "week_start", "week_end", "provider_used", "generated_at")
    list_filter = ("provider_used", "owner")
    readonly_fields = ("id", "generated_at", "created_at", "updated_at")

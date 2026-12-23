from django.contrib import admin

from .models import Insight


@admin.register(Insight)
class InsightAdmin(admin.ModelAdmin):
    list_display = (
        "insight_type",
        "strength",
        "status",
        "headline",
        "correlation_r",
        "p_value",
        "sample_size",
        "computed_at",
    )
    list_filter = ("insight_type", "strength", "status")
    search_fields = ("headline", "explanation", "metric_a", "metric_b")
    readonly_fields = ("id", "fingerprint", "computed_at", "created_at", "updated_at")

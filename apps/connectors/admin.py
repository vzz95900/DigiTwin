from django.contrib import admin

from .models import DataSource, IngestionRun


@admin.register(DataSource)
class DataSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "connector_type", "auth_mode", "has_secrets", "is_active", "last_synced_at")
    list_filter = ("connector_type", "auth_mode", "is_active")
    search_fields = ("name",)
    readonly_fields = ("id", "has_secrets", "last_synced_at", "created_at", "updated_at")


@admin.register(IngestionRun)
class IngestionRunAdmin(admin.ModelAdmin):
    list_display = (
        "source",
        "status",
        "created_count",
        "skipped_count",
        "error_count",
        "started_at",
        "finished_at",
    )
    list_filter = ("status", "source")
    readonly_fields = ("id", "created_at", "updated_at")

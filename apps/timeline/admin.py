from django.contrib import admin

from .models import DailySnapshot, LifeEvent, Tag


@admin.register(Tag)
class TagAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "color", "is_auto")
    search_fields = ("name", "slug")
    list_filter = ("is_auto",)
    prepopulated_fields = {"slug": ("name",)}


@admin.register(LifeEvent)
class LifeEventAdmin(admin.ModelAdmin):
    list_display = (
        "local_date",
        "event_type",
        "title",
        "numeric_value",
        "unit",
        "source",
    )
    list_filter = ("event_type", "source", "tags", "local_date")
    search_fields = ("title", "summary", "dedup_hash")
    date_hierarchy = "local_date"
    readonly_fields = ("id", "dedup_hash", "created_at", "updated_at")
    filter_horizontal = ("tags",)


@admin.register(DailySnapshot)
class DailySnapshotAdmin(admin.ModelAdmin):
    list_display = (
        "day",
        "owner",
        "sleep_hours",
        "total_spend",
        "food_delivery_spend",
        "meeting_count",
        "meeting_hours",
        "commit_count",
        "tracks_played",
        "late_night_browse_mins",
    )
    list_filter = ("owner", "day")
    date_hierarchy = "day"
    readonly_fields = ("id", "created_at", "updated_at")

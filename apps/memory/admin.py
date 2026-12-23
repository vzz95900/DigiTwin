from django.contrib import admin

from .models import MemoryQueryLog


@admin.register(MemoryQueryLog)
class MemoryQueryLogAdmin(admin.ModelAdmin):
    list_display = ("question", "owner", "provider_used", "top_score", "created_at")
    list_filter = ("provider_used", "owner")
    search_fields = ("question", "answer")
    readonly_fields = ("id", "created_at", "updated_at")

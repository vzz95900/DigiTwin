from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = (
        "username",
        "email",
        "email_verified",
        "timezone",
        "preferred_report_tone",
        "is_staff",
    )
    list_filter = ("email_verified", "is_staff", "is_active")
    fieldsets = BaseUserAdmin.fieldsets + (
        (
            "DigiTwin Preferences & Verification",
            {"fields": ("timezone", "preferred_report_tone", "email_verified", "google_sub", "avatar_url")},
        ),
    )

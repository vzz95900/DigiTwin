from django.contrib import admin
from django.urls import include, path

from apps.core.views import health_check, privacy

admin.site.site_header = "DigiTwin Command Center"
admin.site.site_title = "DigiTwin Admin"
admin.site.index_title = "Digital Twin Internals"

urlpatterns = [
    path("admin/", admin.site.urls),
    path("auth/", include("apps.accounts.urls")),
    path("privacy/", privacy, name="privacy"),
    path("api/health/", health_check, name="health"),
    path("api/v1/", include("apps.connectors.urls")),
    path("api/v1/", include("apps.memory.urls")),
    path("status/", include("apps.core.urls")),
    path("", include("apps.dashboard.urls")),
]

from django.urls import path

from . import views

app_name = "dashboard"

urlpatterns = [
    path("", views.overview, name="overview"),
    path("timeline/", views.timeline, name="timeline"),
    path("timeline/export.csv", views.export_events_csv, name="export_events_csv"),
    path("events/<uuid:event_id>/", views.event_detail, name="event_detail"),
    path("events/quick-add/", views.quick_add_event_view, name="quick_add_event"),
    path("insights/", views.insights_view, name="insights"),
    path("insights/recompute/", views.insights_recompute, name="insights_recompute"),
    path("insights/<uuid:insight_id>/status/", views.insight_update_status, name="insight_update_status"),
    path("memory/", views.memory_view, name="memory"),
    path("reports/", views.reports_view, name="reports"),
    path("automations/", views.automations_view, name="automations"),
    path("onboarding/load-demo/", views.load_sample_data_view, name="load_sample_data"),
    path("settings/", views.settings_view, name="settings"),
    path("settings/export.json", views.export_all_data_json, name="export_all_data"),
    path("sources/", views.sources_view, name="sources"),
]

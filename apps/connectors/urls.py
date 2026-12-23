from django.urls import path

from . import api, oauth_views

app_name = "connectors"

urlpatterns = [
    path("ingest/webhook/<uuid:source_id>/", api.ingest_webhook, name="webhook_ingest"),
    path("connectors/google/connect/", oauth_views.google_apps_connect, name="google_apps_connect"),
    path("connectors/google/callback/", oauth_views.google_apps_callback, name="google_apps_callback"),
    path("connectors/spotify/connect/", oauth_views.spotify_connect, name="spotify_connect"),
    path("connectors/spotify/callback/", oauth_views.spotify_callback, name="spotify_callback"),
]

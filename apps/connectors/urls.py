from django.urls import path

from . import api

app_name = "connectors"

urlpatterns = [
    path("ingest/webhook/<uuid:source_id>/", api.ingest_webhook, name="webhook_ingest"),
]

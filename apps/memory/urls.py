from django.urls import path

from . import api

app_name = "memory"

urlpatterns = [
    path("memory/search/", api.search_api, name="search_api"),
    path("memory/ask/", api.ask_api, name="ask_api"),
]

"""URL configuration of the read-only JSON API, mounted at ``/api/v0/``."""

from django.urls import path, re_path

from seldon.api import views
from seldon.api.openapi import openapi_document

app_name = "api"

urlpatterns = [
    path("objects", views.objects, name="objects"),
    path("objects/<str:dia_object_id>", views.object_page, name="object"),
    path(
        "objects/<str:dia_object_id>/forecasts/<str:dia_source_id>",
        views.forecast,
        name="forecast",
    ),
    path("comparison", views.comparison, name="comparison"),
    path("nights", views.nights, name="nights"),
    path("nights/<str:night_name>", views.night, name="night"),
    path("forecasts", views.forecasts, name="forecasts"),
    path("class-search", views.ranked_objects, name="class_search"),
    path("service", views.service, name="service"),
    path("openapi.json", openapi_document, name="openapi"),
    re_path(r"^(?P<path>.*)$", views.not_found, name="not_found"),
]

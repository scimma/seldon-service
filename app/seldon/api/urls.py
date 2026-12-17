"""URL configuration of the read-only JSON API, mounted at ``/api/v0/``."""

from django.urls import path, re_path

from seldon.api import views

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
    re_path(r"^(?P<path>.*)$", views.not_found, name="not_found"),
]

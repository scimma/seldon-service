"""URL configuration for the SELDON service."""

from django.urls import include, path

from seldon import views

urlpatterns = [
    path("healthz", views.healthz, name="healthz"),
    path("api/v0/", include("seldon.api.urls")),
    path("", include("seldon.web.urls")),
]

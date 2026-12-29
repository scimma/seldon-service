"""URL configuration for the SELDON service."""

from django.urls import include, path

from seldon import views
from seldon.mcp.views import mcp

urlpatterns = [
    path("healthz", views.healthz, name="healthz"),
    path("api/v0/", include("seldon.api.urls")),
    path("mcp", mcp, name="mcp"),
    path("", include("seldon.web.urls")),
]

"""URL configuration of the team pages, mounted at the site root."""

from django.urls import path, re_path

from seldon.web import views

app_name = "web"

urlpatterns = [
    path("", views.home, name="home"),
    path("objects", views.objects, name="objects"),
    path("objects/<str:dia_object_id>", views.object_page, name="object"),
    path("comparison", views.comparison, name="comparison"),
    path("nights", views.nights, name="nights"),
    path("connect", views.connect, name="connect"),
    path("team", views.team, name="team"),
    re_path(
        r"^nights/(?P<night>[0-9]{4}-[0-9]{2}-[0-9]{2})$", views.night, name="night"
    ),
]

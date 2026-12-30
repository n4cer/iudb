from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("suche/", views.search, name="search"),
    path("einstellungen/", views.site_settings, name="site_settings"),
    path("healthz", views.healthz, name="healthz"),
    path("metrics", views.metrics, name="metrics"),
]

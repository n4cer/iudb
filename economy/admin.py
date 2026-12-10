from django.contrib import admin

from .models import PlanetStatus


@admin.register(PlanetStatus)
class PlanetStatusAdmin(admin.ModelAdmin):
    list_display = ["coords", "planet_name", "user", "seen_at", "is_latest"]
    list_filter = ["is_latest"]
    search_fields = ["user__username", "planet_name"]

from django.contrib import admin

from .models import Paste


@admin.register(Paste)
class PasteAdmin(admin.ModelAdmin):
    list_display = ["pk", "submitted_at", "submitted_by", "parser_key", "status", "record_count"]
    list_filter = ["status", "parser_key"]
    readonly_fields = ["sha256", "submitted_at", "processed_at", "result"]
    search_fields = ["raw_text"]

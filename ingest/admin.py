from django.contrib import admin

from .models import Paste


@admin.register(Paste)
class PasteAdmin(admin.ModelAdmin):
    list_display = ["pk", "submitted_at", "submitted_by", "parser_key", "status", "record_count", "is_compressed"]
    list_filter = ["status", "parser_key"]
    # The raw text is read-only; large texts are stored compressed and are not found by the search.
    exclude = ["text_plain"]
    readonly_fields = ["raw_text", "sha256", "submitted_at", "processed_at", "result"]
    search_fields = ["text_plain"]

    @admin.display(boolean=True, description="komprimiert")
    def is_compressed(self, obj):
        return obj.is_compressed

    @admin.display(description="Text")
    def raw_text(self, obj):
        return obj.raw_text

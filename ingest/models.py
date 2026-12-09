import hashlib

from django.conf import settings
from django.db import models


def normalize_text(text: str) -> str:
    """Normalize line endings. Otherwise the raw text is left unchanged."""
    return text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class Paste(models.Model):
    """A pasted text. Always stored raw so it can be re-parsed after parser changes
    (the game is in alpha)."""

    class Status(models.TextChoices):
        PENDING = "pending", "wartet"
        OK = "ok", "erkannt"
        PARTIAL = "partial", "teilweise erkannt"
        UNRECOGNIZED = "unrecognized", "nicht erkannt"
        ERROR = "error", "Fehler"

    raw_text = models.TextField("Text")
    sha256 = models.CharField(max_length=64, db_index=True, editable=False)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="pastes"
    )
    submitted_at = models.DateTimeField(auto_now_add=True, db_index=True)

    parser_key = models.CharField("Parser", max_length=50, blank=True, db_index=True)
    parser_version = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.PENDING, db_index=True)
    message = models.CharField(max_length=500, blank=True)
    record_count = models.PositiveIntegerField("Datensätze", default=0)
    result = models.JSONField(default=list, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "eingefügter Text"
        verbose_name_plural = "eingefügte Texte"
        ordering = ["-submitted_at"]

    def __str__(self):
        return f"#{self.pk} {self.parser_key or '?'} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        self.raw_text = normalize_text(self.raw_text)
        self.sha256 = text_hash(self.raw_text)
        super().save(*args, **kwargs)

    @property
    def preview(self):
        first = next((line.strip() for line in self.raw_text.splitlines() if line.strip()), "")
        return first[:120]

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class SiteSettings(models.Model):
    """Installation settings the admin can change at runtime (exactly one row)."""

    alliance_name = models.CharField("Allianzname", max_length=100, default="Meine Allianz")
    alliance_tag = models.CharField("Allianztag", max_length=20, blank=True)
    game_url = models.URLField("Spiel-URL", default="https://iceuniverse.de")

    rating_very_good_min = models.PositiveSmallIntegerField(
        "Bewertung „sehr gut“ ab Lebensbedingungen (%)", default=140
    )
    rating_medium_min = models.PositiveSmallIntegerField("Bewertung „mittel“ ab Lebensbedingungen (%)", default=60)
    scan_fresh_days = models.PositiveSmallIntegerField(
        "Scan gilt als frisch bis (Tage)", default=3, validators=[MinValueValidator(1)]
    )
    scan_old_days = models.PositiveSmallIntegerField(
        "Scan gilt als veraltet ab (Tage)",
        default=14,
        validators=[MinValueValidator(1), MaxValueValidator(3650)],
    )
    reservation_days = models.PositiveSmallIntegerField(
        "Planetenreservierung gilt (Tage)",
        default=14,
        validators=[MinValueValidator(1), MaxValueValidator(365)],
        help_text="Danach verfällt eine Reservierung, wenn sie nicht verlängert wird.",
    )

    class Meta:
        verbose_name = "Einstellungen"
        verbose_name_plural = "Einstellungen"

    def __str__(self):
        return "Einstellungen"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

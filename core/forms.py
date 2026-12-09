from django import forms

from .models import SiteSettings


class SiteSettingsForm(forms.ModelForm):
    class Meta:
        model = SiteSettings
        fields = [
            "alliance_name",
            "alliance_tag",
            "game_url",
            "rating_very_good_min",
            "rating_medium_min",
            "scan_fresh_days",
            "scan_old_days",
            "reservation_days",
        ]

    def clean(self):
        data = super().clean()
        if data.get("rating_medium_min") is not None and data.get("rating_very_good_min") is not None:
            if data["rating_medium_min"] >= data["rating_very_good_min"]:
                self.add_error("rating_medium_min", "Muss kleiner als die Schwelle für „sehr gut“ sein.")
        if data.get("scan_fresh_days") and data.get("scan_old_days"):
            if data["scan_fresh_days"] >= data["scan_old_days"]:
                self.add_error("scan_fresh_days", "Muss kleiner als „veraltet ab“ sein.")
        return data

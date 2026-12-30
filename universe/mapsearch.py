"""Filters of the map of all galaxies: which systems match."""

from django import forms

from scans.filters import ScanFilterForm
from scans.models import Planet

from .models import Alliance, Occupation


class MapFilterForm(forms.Form):
    q = forms.CharField(
        label="Spieler", required=False, max_length=50, widget=forms.TextInput(attrs={"type": "search"})
    )
    alliance = forms.ChoiceField(label="Allianz", required=False)
    free = forms.ChoiceField(
        label="Freie Planeten",
        required=False,
        choices=[
            ("", "egal"),
            ("medium", "mittel oder besser"),
            ("very-good", "sehr gut oder besser"),
            ("outstanding", "herausragend"),
            ("ice", "Eisquelle"),
        ],
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        tags = Alliance.objects.order_by("tag").values_list("tag", flat=True)
        self.fields["alliance"].choices = [("", "alle")] + [(tag, f"[{tag}]") for tag in tags]

    def systems(self) -> set[tuple[int, int]] | None:
        """(galaxy, system) of the matches, None without a filter. Player and alliance have to fit
        the same planet; the free planet only has to be in the same system."""
        data = self.cleaned_data if self.is_valid() else {}
        found = []
        name, alliance = data.get("q", "").strip(), data.get("alliance")
        if name or alliance:
            colonies = Occupation.objects.filter(owner__isnull=False)
            if name:
                colonies = colonies.filter(owner__name__icontains=name)
            if alliance:
                colonies = colonies.filter(owner__alliance__tag=alliance)
            found.append(set(colonies.values_list("planet__galaxy", "planet__system")))
        if data.get("free"):
            # the rules of the scan list, so that both show the same planets
            scans = ScanFilterForm({"rating": data["free"], "occupancy": "unreserved"})
            planets = scans.filter(Planet.objects.filter(latest_geoscan__isnull=False))
            found.append(set(planets.order_by().values_list("galaxy", "system")))
        return set.intersection(*found) if found else None

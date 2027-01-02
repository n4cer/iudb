"""What a new building really brings on a planet: its base values with the density of the planet, the
government and the member's research bonuses.

Checked on 2027-01-02 against the production the game reports for planets whose buildings are known:

- Iron, chemicals and ice are multiplied with the density of the planet: 180 Chemie at 225,6 % and
  Diktatur, less 20 upkeep, are 426,69 per hour. Energy and research have no density.
- The government multiplies on top: Diktatur "+10 % Rohstoffproduktion" for the same three resources,
  "+5 % Umwandlungsproduktion" for conversions (what goes in grows by the same 5 %), Demokratie
  "+15 % Forschungspunkte pro Stunde". Upkeep is not changed.
- Research bonuses ("forschung prozent: 5") multiply each other: Internet, Universität and planetarer
  Supercomputer make 1.05 × 1.08 × 1.13 = 1.2814, and a lab of 50 brings 64,07 points.
- A bonus building works on its own planet, research on all. Laboratories bring less the more there are
  (``lab_points``). The game API says both itself ("researchPreview" of a laboratory).
- The ice of the Mondbergwerk is the same everywhere (22,32), its iron and chemicals are not.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from django.db.models import F, Max

from economy.models import PlanetStatus
from scans.models import Planet
from techtree.effects import Effects
from techtree.models import Government, TechItem

# resource key -> field of a geo scan, and key in ``PlanetStatus.geology``
DENSITIES = {"eisen": "iron_density", "chemie": "chem_density", "eis": "ice_density"}
FIXED = {("Mondbergwerk", "eis")}
BONUS = re.compile(r"([+\-−])\s*(\d+(?:,\d+)?)\s*%\s+(Rohstoffproduktion|Umwandlungsproduktion|Forschungspunkte)\b.*")


@dataclass(frozen=True)
class Bonus:
    """Factors of a government."""

    raw: float = 1
    converted: float = 1
    research: float = 1


def bonus_of(texts: list[str]) -> Bonus:
    """From the effect texts of a government ("+10 % Rohstoffproduktion")."""
    names = {"Rohstoffproduktion": "raw", "Umwandlungsproduktion": "converted", "Forschungspunkte": "research"}
    factors = {}
    for text in texts or []:
        if match := BONUS.fullmatch(text.strip()):
            share = float(match[2].replace(",", ".")) / 100
            factors[names[match[3]]] = 1 + (share if match[1] == "+" else -share)
    return Bonus(**factors)


def bonuses(keys) -> dict[str, Bonus]:
    """By the key of the government. One whose effects are not known yet changes nothing."""
    return {g.key: bonus_of(g.effects) for g in Government.objects.filter(key__in=set(keys))}


def _factors(values: dict) -> dict[str, float]:
    return {key: values[name] / 100 for key, name in DENSITIES.items() if values.get(name) is not None}


def _reported(status: PlanetStatus) -> dict[str, float]:
    entries = {name: status.geology.get(name) or {} for name in DENSITIES.values()}
    return _factors({name: entry.get("current", entry.get("initial")) for name, entry in entries.items()})


def densities(statuses: dict[int, list[PlanetStatus]]) -> dict[int, dict[str, dict[str, float]]]:
    """Density factors by user id, coordinates and resource key. Only the game API tells them, so for
    a planet whose newest snapshot is a copied page an older one counts, or else the last geo scan."""
    result = {pk: {s.coords: found for s in latest if (found := _reported(s))} for pk, latest in statuses.items()}
    open_ = {(pk, s.coords): s for pk, latest in statuses.items() for s in latest if s.coords not in result[pk]}
    if not open_:
        return result
    places = {"galaxy__in": {s.galaxy for s in open_.values()}, "system__in": {s.system for s in open_.values()}}
    # the research points of one planet are only in the responses of the game API
    older = PlanetStatus.objects.filter(
        user__in={pk for pk, _ in open_}, fp_planet_per_hour__isnull=False, **places
    ).order_by()
    newest = older.values("user", "galaxy", "system", "position").annotate(newest=Max("pk"))
    for status in PlanetStatus.objects.filter(pk__in=[row["newest"] for row in newest]):
        if (status.user_id, status.coords) in open_ and (found := _reported(status)):
            result[status.user_id][status.coords] = found
    scans = Planet.objects.filter(latest_geoscan__isnull=False, **places).values(
        "galaxy", "system", "position", **{name: F(f"latest_geoscan__{name}") for name in DENSITIES.values()}
    )
    scanned = {f"{row['galaxy']}:{row['system']}:{row['position']}": _factors(row) for row in scans}
    for pk, coords in open_:
        if coords not in result[pk] and scanned.get(coords):
            result[pk][coords] = scanned[coords]
    return result


def lab_points(item: TechItem, effects: Effects, base: float) -> float:
    """What one more laboratory brings without bonuses. ``base``: the research points of all planets
    without bonuses at the time it is finished; what it brings then stays."""
    points = effects.research
    for threshold, fewer in (item.attributes or {}).get("research_tiers") or []:
        if base >= threshold - 0.01:
            points = fewer
    return points


@dataclass
class Yields:
    """What buildings bring one member. Without known densities or a government: the base values."""

    bonus: Bonus = field(default_factory=Bonus)
    density: dict[str, dict[str, float]] = field(default_factory=dict)  # coordinates -> resource key -> factor
    _per_hour: dict[tuple[int, str], dict[str, float]] = field(default_factory=dict, repr=False)

    def per_hour(self, item: TechItem, effects: Effects, place: str) -> dict[str, float]:
        """Fixed production, negative for upkeep, of one building at ``place`` ("": not known where)."""
        if (item.pk, place) not in self._per_hour:
            here = self.density.get(place, {})
            result: Counter = Counter()
            for key, amount in effects.per_hour.items():
                raw = key in DENSITIES and amount > 0 and (item.name, key) not in FIXED
                result[key] = amount * here.get(key, 1) * self.bonus.raw if raw else amount
            self._per_hour[item.pk, place] = dict(result)
        return self._per_hour[item.pk, place]

    def conversion(self, effects: Effects) -> dict[str, float]:
        return {key: amount * self.bonus.converted for key, amount in effects.conversion.items()}

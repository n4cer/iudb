"""Numbers behind the effect texts of a building ("+20 Eisen", "Betriebskosten: −1 Energie/h").

The texts are written by the parsers from the building page and the game API. They are base values:
densities, government and other bonuses of a planet come on top (``planning.production``). Of the
percentages only the bonus on research points is read.

A conversion the player sets by hand ("Bis zu 20 Stahl/h (über Umwandlung einstellbar)", in the game
API "stahl kapazitaet: 20") is kept apart from the fixed production, as what it does at full load.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .models import Resource

NUMBER = r"\d[\d.]*(?:,\d+)?"
# "+20 Eisen", "−20 Chemie/h", "+19,65 Eis/h (effektiv)"
PER_HOUR = re.compile(rf"([+\-−])\s*({NUMBER})\s+([^\d%/()]+?)(?:/h)?(?:\s*\(effektiv\))?")
# "+50.000 chemie_lagerkapazitaet", "+2.500 eis_wasser_lagerkapazitaet"
STORAGE = re.compile(rf"\+\s*({NUMBER})\s+(\w+)_lagerkapazitaet")
HOUSING = re.compile(rf"\+\s*({NUMBER})\s+Einwohnerkapazität")
# "Bis zu 20 Stahl/h (über Umwandlung einstellbar)", "stahl kapazitaet: 20",
# "wasserproduktionskapazitaet: 10"
CONVERSION = re.compile(
    rf"Bis zu ({NUMBER})\s+(\w+)/h \(über Umwandlung einstellbar\)|(\w+?)(?: |produktions)kapazitaet: ({NUMBER})"
)
# What one unit takes. Two to one is a rule of the game (from a member, 2026-12-31). The energy is what
# the game names: "−40 Eisen/h · −10 Energie/h" for 20 Stahl on the page of the small steel works,
# "Wasser-Energie pro Stunde: 5" for 10 Wasser in the API. The rolling mills have fixed upkeep instead.
CONVERTED_FROM = {
    "stahl": {"eisen": 2, "energie": 0.5},
    "wasser": {"eis": 2, "energie": 0.5},
    "vv4a": {"stahl": 2},
}
# "forschung prozent: 5", "forschung prozent global: 11"; a building without "global" works on its planet
RESEARCH_BONUS = re.compile(rf"forschung prozent( global)?: ({NUMBER})")
UPKEEP = "Betriebskosten:"
RESEARCH_POINTS = "forschungspunkte"


@dataclass
class Effects:
    """What one building or research adds."""

    per_hour: dict[str, float] = field(default_factory=dict)  # resource key -> amount
    research: float = 0  # research points per hour
    research_bonus: float = 0  # 0.05: 5 % more research points
    bonus_everywhere: bool = False  # on all planets
    storage: dict[str, float] = field(default_factory=dict)  # resource key -> capacity
    housing: float = 0  # room for inhabitants
    # resource key -> amount per hour at full load, negative for what is used up
    conversion: dict[str, float] = field(default_factory=dict)

    @property
    def converts_to(self) -> str:
        """Key of the resource a conversion makes, "" without one."""
        return next((key for key, amount in self.conversion.items() if amount > 0), "")

    def __bool__(self) -> bool:
        return bool(
            self.per_hour or self.research or self.research_bonus or self.storage or self.housing or self.conversion
        )


def _number(text: str) -> float:
    return float(text.replace(".", "").replace(",", "."))


def effects_of(texts: list[str]) -> Effects:
    result = Effects()
    for text in texts or []:
        if storage := STORAGE.fullmatch(text.strip()):
            for name in storage[2].split("_"):
                if name in Resource.ALIASES:
                    result.storage[Resource.key_for(name)] = _number(storage[1])
            continue
        if bonus := RESEARCH_BONUS.fullmatch(text.strip()):
            result.research_bonus, result.bonus_everywhere = _number(bonus[2]) / 100, bool(bonus[1])
            continue
        if conversion := CONVERSION.fullmatch(text.strip()):
            name, amount = conversion[2] or conversion[3], _number(conversion[1] or conversion[4])
            key = Resource.key_for(name) if name.lower() in Resource.ALIASES else ""
            if key in CONVERTED_FROM:
                used = {source: -amount * share for source, share in CONVERTED_FROM[key].items()}
                result.conversion = {key: amount} | used
            continue
        if housing := HOUSING.search(text):
            result.housing += _number(housing[1])
            continue
        if text.startswith(UPKEEP):
            text = text[len(UPKEEP) :]
        elif ":" in text:
            continue  # "Zufriedenheit: +0,1 …", "Bringt: Einmalig +500 Eisen"
        for part in text.split("·"):
            match = PER_HOUR.fullmatch(part.strip())
            if not match:
                continue
            amount = _number(match[2]) * (1 if match[1] == "+" else -1)
            name = match[3].strip().lower()
            if name == RESEARCH_POINTS:
                result.research += amount
            elif name in Resource.ALIASES:
                key = Resource.key_for(name)
                result.per_hour[key] = result.per_hour.get(key, 0) + amount
    return result

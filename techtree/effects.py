"""Numbers behind the effect texts of a building ("+20 Eisen", "Betriebskosten: −1 Energie/h").

The texts are written by the parsers from the building page and the game API. They are base values:
densities, government and other bonuses of a planet come on top. A conversion the player sets by
hand ("Bis zu 20 Stahl/h (über Umwandlung einstellbar)") is left out, and so are percentages.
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
UPKEEP = "Betriebskosten:"
RESEARCH_POINTS = "forschungspunkte"


@dataclass
class Effects:
    """What one building adds."""

    per_hour: dict[str, float] = field(default_factory=dict)  # resource key -> amount
    research: float = 0  # research points per hour
    storage: dict[str, float] = field(default_factory=dict)  # resource key -> capacity
    housing: float = 0  # room for inhabitants

    def __bool__(self) -> bool:
        return bool(self.per_hour or self.research or self.storage or self.housing)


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

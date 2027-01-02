"""The tech tree as the planning needs it, loaded once.

A plan page works out several plans, tries other orders and looks at many members. All of that reads
the same items, costs and requirements, so they are loaded together, with a handful of queries.
"""

from __future__ import annotations

from collections import defaultdict
from functools import cached_property

from techtree.effects import Effects, effects_of
from techtree.graph import requirement_maps, topological
from techtree.models import Cost, Resource, TechItem

POPULATION = "bevoelkerung"


def has_levels(item: TechItem) -> bool:
    return bool((item.attributes or {}).get("levels")) or ((item.attributes or {}).get("max_level") or 0) > 1


def titled(item: TechItem, amount: int) -> str:
    """ "10 × Mine", "Lager Stufe 4", "Robotik"."""
    if item.kind == TechItem.Kind.RESEARCH:
        return item.name
    if has_levels(item):
        return f"{item.name} Stufe {amount}"
    return f"{amount} × {item.name}" if amount > 1 else item.name


class Catalog:
    def __init__(self):
        self.requires, self.alternatives = requirement_maps()
        self.items: dict[int, TechItem] = {item.pk: item for item in TechItem.objects.defer("description")}
        self.research = {pk for pk, item in self.items.items() if item.kind == TechItem.Kind.RESEARCH}
        # items that count for all planets
        self.everywhere = self.research | {
            pk for pk, item in self.items.items() if (item.attributes or {}).get("limit_scope") == "Spieler"
        }
        self._effects: dict[int, Effects] = {}

    @cached_property
    def costs(self) -> dict[int, dict[str, int]]:
        """Neutral costs by item id and resource key."""
        result: dict[int, dict[str, int]] = defaultdict(dict)
        for item_id, key, amount in Cost.objects.values_list("item_id", "resource__key", "amount"):
            result[item_id][key] = amount
        return result

    @cached_property
    def resources(self) -> dict[str, str]:
        """Names of the resources by key, in the order they are shown."""
        names = dict(Resource.objects.values_list("key", "name"))
        names.setdefault(POPULATION, "Bevölkerung")
        return names

    @cached_property
    def names(self) -> dict[int, str]:
        return {pk: item.name for pk, item in self.items.items()}

    def options(self, item_id: int, required_id: int) -> set[int]:
        """The items that fulfil a requirement: the required one and its alternatives."""
        return {required_id} | self.alternatives.get((item_id, required_id), set())

    def effects(self, item: TechItem) -> Effects:
        if item.pk not in self._effects:
            self._effects[item.pk] = effects_of(item.effects)
        return self._effects[item.pk]

    @cached_property
    def research_bonuses(self) -> dict[int, tuple[float, bool]]:
        """Item id -> (share, whether it works on all planets) of what raises the research points."""
        found = {pk: self.effects(item) for pk, item in self.items.items() if item.kind != TechItem.Kind.SHIP}
        return {
            pk: (effects.research_bonus, effects.bonus_everywhere or pk in self.research)
            for pk, effects in found.items()
            if effects.research_bonus
        }

    def sort(self, ids: set[int]) -> tuple[list[int], bool]:
        """Requirements first; the second value tells whether the tech tree has a circle there."""
        return topological(ids, self.requires, self.names)

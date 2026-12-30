"""Which requirements of an item are met, planet by planet.

A building has to stand on the planet where something is built with it (maintainer, 2026-12-30).
Research counts for all planets. A building needed by a research may stand anywhere, and so may one
the game allows only once per player.
"""

from __future__ import annotations

from collections import defaultdict, deque

from .catalog import Catalog


class Requirements:
    """``there``: item ids by place, "" for "somewhere, no matter where", which counts for every
    place. ``unplaced``: the member has them, but nobody knows on which planet. Without
    ``by_planet`` (no planet's buildings are known) every building counts wherever it is."""

    def __init__(self, catalog: Catalog, there: dict[str, set[int]], unplaced: set[int], by_planet: bool):
        self.catalog = catalog
        self.by_planet = by_planet
        self.there: dict[str, set[int]] = defaultdict(set)
        for place, ids in there.items():
            self.there[place] |= ids
        self.anywhere = set(unplaced).union(*there.values())

    def add(self, place: str, ids: set[int]) -> None:
        self.there[place] |= ids
        self.anywhere |= ids

    def counts_everywhere(self, item_id: int) -> bool:
        """Whether it does not matter on which planet the item is."""
        return not self.by_planet or item_id in self.catalog.everywhere

    def has(self, item_id: int, place: str) -> bool:
        if item_id in self.there.get(place, ()) or item_id in self.there.get("", ()):
            return True
        return item_id in self.anywhere and self.counts_everywhere(item_id)

    def _met(self, item_id: int, required_id: int, place: str) -> bool:
        options = self.catalog.options(item_id, required_id)
        if item_id in self.catalog.research:
            return bool(options & self.anywhere)
        return any(self.has(option, place) for option in options)

    def open(self, item_id: int, place: str) -> list[int]:
        """The direct requirements that are not met."""
        needed = self.catalog.requires.get(item_id, {})
        return [r for r in needed if r != item_id and not self._met(item_id, r, place)]

    def met(self, item_id: int, place: str) -> bool:
        return not self.open(item_id, place)

    def missing(self, item_id: int, place: str) -> set[int]:
        """All (also indirect) requirements still to be done to build the item at ``place``."""
        if self.has(item_id, place):
            return set()
        seen: set[int] = set()
        queue = deque([item_id])
        while queue:
            for required_id in self.open(queue.popleft(), place):
                if required_id not in seen and required_id != item_id:
                    seen.add(required_id)
                    queue.append(required_id)
        return seen

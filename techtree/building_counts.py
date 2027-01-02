"""How many of each building the members have on all their planets together."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

from .models import MemberPlanet, OwnedTech, TechItem


@dataclass
class BuildingCount:
    """``count`` None: the member has the building, but nothing tells how many."""

    item: TechItem
    count: int | None = None
    at_least: bool = False  # the member may have more: a planet or a building type was not copied
    seen_at: datetime | None = None  # of a sum over planets: the oldest list in it


def _known_coords(users) -> dict[int, set[tuple]]:
    """Coordinates of the members' planets that other pages tell about: a planet whose buildings
    page was never copied may be known from these only."""
    # Read-only lookups in other apps; imported here to keep the apps' import graph flat.
    from economy.models import PlanetStatus
    from universe.models import Occupation

    known = defaultdict(set)
    statuses = PlanetStatus.objects.filter(user__in=users, is_latest=True)
    for user_id, *coords in statuses.values_list("user_id", "galaxy", "system", "position"):
        known[user_id].add(tuple(coords))
    # the owner's name in the game is the username, any case
    by_name = {user.username.lower(): user.pk for user in users}
    occupations = Occupation.objects.filter(owner__isnull=False)
    for name, *coords in occupations.values_list(
        "owner__name", "planet__galaxy", "planet__system", "planet__position"
    ).iterator():
        if user_id := by_name.get(name.lower()):
            known[user_id].add(tuple(coords))
    return known


def building_counts(users) -> dict[int, dict[int, BuildingCount]]:
    """Counts by user id and item id, with the same few queries for any number of members.

    The building JSON tells the total (``OwnedTech.count``). Without it, or if the lists of the
    planets are newer, the lists are added up. The sum is a lower limit as long as a known planet
    has no list, or a copy that lacks building types does not show this one."""
    users = list(users)
    result: dict[int, dict[int, BuildingCount]] = {user.pk: {} for user in users}
    marks = OwnedTech.objects.filter(user__in=users, item__kind=TechItem.Kind.BUILDING).select_related("item")
    for mark in marks:
        result[mark.user_id][mark.item_id] = BuildingCount(mark.item, mark.count, seen_at=mark.counted_at)

    planets = defaultdict(list)
    for planet in MemberPlanet.objects.filter(user__in=users).prefetch_related("buildings__item"):
        planets[planet.user_id].append(planet)
    known = _known_coords(users)
    for user_id, own in planets.items():
        listed = {(p.galaxy, p.system, p.position) for p in own if p.buildings_seen_at}
        all_listed = all(p.buildings_seen_at for p in own) and known[user_id] <= listed
        _add_sums(result[user_id], [p for p in own if p.buildings_seen_at], all_listed)
    return result


def _add_sums(counts: dict[int, BuildingCount], planets: list[MemberPlanet], all_listed: bool) -> None:
    rows = defaultdict(list)  # item id -> (planet, building)
    for planet in planets:
        for building in planet.buildings.all():
            if building.item_id:
                rows[building.item_id].append((planet, building))
    # planets that may have more types than their list shows
    partial = {planet.pk for planet in planets if planet.buildings_hidden}
    for item_id, found in rows.items():
        total = sum(building.count for _, building in found)
        if not total:
            continue  # only under construction
        exact = all_listed and partial <= {planet.pk for planet, _ in found}
        # an exact sum also depends on the planets that do not have the building
        seen_at = min(planet.buildings_seen_at for planet in (planets if exact else [p for p, _ in found]))
        before = counts.get(item_id)
        if before and before.count is not None:
            newer = before.seen_at is None or seen_at > before.seen_at
            if not newer or (not exact and total <= before.count):
                continue
        counts[item_id] = BuildingCount(found[0][1].item, total, not exact, seen_at)

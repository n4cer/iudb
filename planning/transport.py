"""How a member's own transporters carry something from one planet to another, and how long it takes.

Every ship is planned on its own: it is back for the next flight after flying there, unloading and
flying home. Ships that are in the air now count from the moment they are home again. If all ships of
a planet together cannot load everything, they fly several times.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from math import ceil

from django.db.models import Q

from fleet.flight_time import flight_seconds, speed_of
from fleet.models import DELIVERY_MISSIONS, OUTBOUND, UNLOADING, Flight
from ingest.parsers.util import parse_coords
from logistics.calculator import SPACE, capacities, cargo_class
from techtree.models import Resource, TechItem

UNLOAD = 5 / 60  # hours; the same in all flights seen so far
BACK = ("Rückflug", "Zurückgerufen")  # the target of such a flight is the planet the ships belong to


@dataclass
class Traffic:
    """What is in the air, in hours from now."""

    cargo: dict[str, list[tuple[float, Counter]]] = field(default_factory=dict)  # target -> (usable from, by key)
    # home -> (hours, name, count, place): back home at that time, or on the way back from ``place`` then
    ships: dict[str, list[tuple[float, str, int, str]]] = field(default_factory=dict)


def traffic_of(seen: dict[int, dict[str, datetime]], now: datetime) -> dict[int, Traffic]:
    """The traffic by user id. ``seen``: by user id, when the stock of each of their planets was seen.
    What landed after that is not part of the stock yet."""
    result = {user_id: Traffic(defaultdict(list), defaultdict(list)) for user_id in seen}
    owners = defaultdict(list)
    for user_id, places in seen.items():
        for place in places:
            owners[place].append(user_id)
    coords = [found for place in owners if (found := parse_coords(place))]
    oldest = min((moment for places in seen.values() for moment in places.values()), default=now)
    theirs = Q(
        galaxy__in={c[0] for c in coords}, system__in={c[1] for c in coords}, position__in={c[2] for c in coords}
    )
    for flight in Flight.objects.filter(Q(user__in=list(seen)) | theirs, arrival_at__gt=min(oldest, now)):
        hours = (flight.arrival_at - now).total_seconds() / 3600
        delivers = flight.mission in DELIVERY_MISSIONS and flight.direction in (OUTBOUND, UNLOADING)
        landed = hours + (UNLOAD if flight.direction == OUTBOUND else 0)
        if delivers and flight.cargo:
            load = Counter()
            for entry in flight.cargo:
                load[Resource.key_for(entry["resource"])] += entry["amount"]
            for user_id in owners.get(flight.target, ()):
                if flight.arrival_at > seen[user_id][flight.target]:
                    result[user_id].cargo[flight.target].append((max(landed, 0), load))
        if flight.user_id not in result or hours < 0:
            continue
        ships = result[flight.user_id].ships
        for ship in flight.ships or []:
            name, count = ship.get("name") or "", ship.get("count") or 0
            if flight.direction in BACK:
                ships[flight.target].append((hours, name, count, flight.target))
            elif delivers and not flight.hands_over_ships:
                ships[flight.origin].append((landed, name, count, flight.target))
    return result


@dataclass(eq=False)
class Ship:
    item: TechItem
    room: dict[str, int]  # by cargo class
    free: float = 0  # hours from now


@dataclass
class Trip:
    leaves: float  # hours from now
    flight: float  # one way
    arrives: float  # everything is unloaded
    ships: list[Ship]
    rounds: int = 1

    @property
    def names(self) -> list[tuple[str, int]]:
        return list(Counter(ship.item.name for ship in self.ships).items())


def _hours(origin: str, target: str, item: TechItem) -> float | None:
    """One way with a ship of this type; None if that is not known."""
    a, b, speed = parse_coords(origin), parse_coords(target), speed_of(item.name, item)
    seconds = flight_seconds(a, b, speed) if a and b and speed else None
    return None if seconds is None else seconds / 3600


def _enough(ships: list[Ship], needs: dict[str, int]) -> list[Ship]:
    """As few of the ships as possible that take everything along; [] if they cannot."""
    chosen, left = [], dict(needs)
    for ship in sorted(ships, key=lambda ship: -sum(min(ship.room.get(k, 0), n) for k, n in needs.items())):
        if any(left[name] > 0 and ship.room.get(name) for name in left):
            chosen.append(ship)
            left = {name: amount - ship.room.get(name, 0) for name, amount in left.items()}
    if any(amount > 0 for amount in left.values()):
        return []
    for ship in reversed(chosen[:]):  # a later one may have made an earlier one superfluous
        if all(amount + ship.room.get(name, 0) <= 0 for name, amount in left.items()):
            chosen.remove(ship)
            left = {name: amount + ship.room.get(name, 0) for name, amount in left.items()}
    return chosen


class Transporters:
    """The ships of a member that can carry something, by the planet they stand on or return to."""

    def __init__(self, there: dict[str, Counter], traffic: Traffic, items: dict[int, TechItem]):
        self.at: dict[str, list[Ship]] = defaultdict(list)
        for place, ships in there.items():
            for item_id, count in ships.items():
                self._add(place, items.get(item_id), count, 0)
        by_name = {item.name.casefold(): item for item in items.values() if item.kind == TechItem.Kind.SHIP}
        for home, ships in traffic.ships.items():
            for hours, name, count, place in ships:
                item = by_name.get(name.casefold())
                back = _hours(place, home, item) if item else None
                if back is not None:
                    self._add(home, item, count, max(hours, 0) + back)

    def _add(self, place: str, item: TechItem | None, count: int, free: float) -> None:
        room = capacities(item) if item else {}
        if room:
            self.at[place] += [Ship(item, room, free) for _ in range(count)]

    def trip(self, origin: str, target: str, amounts: dict[str, int], ready: float = 0) -> Trip | None:
        """The flight that brings the amounts (by resource key) first; None without a ship for them."""
        needs: Counter = Counter()
        for key, amount in amounts.items():
            needs[cargo_class(key)] += amount * SPACE.get(key, 1)
        able = [(ship, _hours(origin, target, ship.item)) for ship in self.at.get(origin, ())]
        able = [(ship, hours) for ship, hours in able if hours is not None and any(ship.room.get(k) for k in needs)]
        if not able or any(not any(ship.room.get(name) for ship, _ in able) for name in needs):
            return None
        best = None
        for slowest in sorted({hours for _, hours in able}):
            for leaves in sorted({max(ship.free, ready) for ship, _ in able}):
                ships = _enough([s for s, hours in able if hours <= slowest and s.free <= leaves], needs)
                if ships:
                    if best is None or leaves + slowest + UNLOAD < best.arrives:
                        best = Trip(leaves, slowest, leaves + slowest + UNLOAD, ships)
                    break
        if best is not None:
            return best
        rounds = max(ceil(n / sum(ship.room.get(name, 0) for ship, _ in able)) for name, n in needs.items())
        leaves, flight = max(ready, *(ship.free for ship, _ in able)), max(hours for _, hours in able)
        arrives = leaves + (2 * rounds - 1) * flight + rounds * UNLOAD
        return Trip(leaves, flight, arrives, [ship for ship, _ in able], rounds)

    def book(self, trip: Trip) -> None:
        for ship in trip.ships:
            ship.free = trip.arrives + trip.flight

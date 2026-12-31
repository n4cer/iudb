"""What each planet lacks for its next buildings and ships, and which own planet can send it.

The schedule counts the resources of all planets together, but in the game the planet that builds has
to have them. For every planet of a plan this adds up what starts there within ``HORIZON`` hours, at
least the next order, and compares it with the stock and production of that planet. What is lacking
comes from other own planets, as far as they do not need it for their own next orders. The rest is
either produced by them until then, or has to be ordered.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from math import ceil, floor

from economy.models import PLAYER_WIDE
from fleet.models import Flight
from ingest.parsers.util import parse_coords
from logistics.models import NOT_TRANSPORTABLE, Order, OrderLine
from techtree.models import Resource

from .forecast import FAR, RESEARCH, Forecast, at
from .orders import order_link
from .outlook import Outlook

HORIZON = 24


@dataclass
class Transfer:
    """What an own planet can send right now."""

    place: str
    name: str
    amounts: list[tuple[str, int]] = field(default_factory=list)  # (resource name, amount)


@dataclass
class Supply:
    """One planet and what it lacks. The amounts are (resource name, amount)."""

    place: str
    name: str
    start: datetime | None  # of the first order
    steps: list[str] = field(default_factory=list)
    known: bool = True  # its stock is known
    missing: list[tuple[str, int]] = field(default_factory=list)
    transfers: list[Transfer] = field(default_factory=list)
    ordered: list[tuple[str, int]] = field(default_factory=list)  # part of an open order
    produced: list[tuple[str, int]] = field(default_factory=list)  # other own planets make it until then
    rest: list[tuple[str, int]] = field(default_factory=list)
    order_url: str = ""  # a new order for the rest


@dataclass
class _Demand:
    steps: list[str] = field(default_factory=list)
    spends: list[tuple[float, dict[str, int]]] = field(default_factory=list)  # (hours from now, by resource key)

    def reserve(self, key: str, rate: float) -> float:
        """How much has to be in stock now to pay everything in time."""
        spent, most = 0.0, max(-rate * HORIZON, 0)
        for time, spend in self.spends:
            spent += spend.get(key, 0)
            most = max(most, spent - rate * time)
        return most


def _demands(forecast: Forecast) -> dict[str, _Demand]:
    """What starts next on each planet, the planet with the earliest order first."""
    blocks = [
        (block.start, block, run)
        for run in forecast.runs
        if run.lane.kind != RESEARCH and run.lane.place
        for block in run.blocks
        if block.start < FAR
    ]
    result: dict[str, _Demand] = {}
    counts: dict[str, Counter] = defaultdict(Counter)
    runs = {}
    for start, block, run in sorted(blocks, key=lambda entry: entry[0]):
        place = run.lane.place
        if place in result and start > HORIZON:
            continue
        result.setdefault(place, _Demand()).spends.append((start, block.part.spend))
        counts[place][id(run)] += block.part.count
        runs[id(run)] = run
    for place, found in counts.items():
        for key, count in found.items():
            step = runs[key].step
            some = not step.level_to and count < step.count
            title = step.title if not some else f"{count} × {step.item.name}" if count > 1 else step.item.name
            result[place].steps.append(title)
    return result


def _on_the_way(places: set[str]) -> dict[str, Counter]:
    """What active transports bring to the planets, by place and resource key."""
    coords = [parse_coords(place) for place in places if parse_coords(place)]
    flights = (
        Flight.objects.active()
        .deliveries()
        .filter(
            galaxy__in={c[0] for c in coords}, system__in={c[1] for c in coords}, position__in={c[2] for c in coords}
        )
    )
    result: dict[str, Counter] = defaultdict(Counter)
    for flight in flights:
        if flight.target in places:
            for entry in flight.cargo or []:
                result[flight.target][Resource.key_for(entry["resource"])] += entry["amount"]
    return result


def _ordered(user) -> dict[str, Counter]:
    """What is still open in the member's orders, by target and resource key."""
    lines = OrderLine.objects.with_delivered().filter(
        order__requester=user, order__status=Order.Status.OPEN, resource__isnull=False
    )
    result: dict[str, Counter] = defaultdict(Counter)
    for line in lines.select_related("order", "resource"):
        result[line.order.coords][line.resource.key] += line.remaining
    return result


def _distance(one: str, other: str) -> tuple[int, int, int]:
    a, b = parse_coords(one), parse_coords(other)
    return (abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2])) if a and b else (99, 0, 0)


def supplies(outlook: Outlook, purpose: str = "") -> list[Supply]:
    """The planets of the plan on which something is built next, soonest first. Without a known stock
    of any planet there is nothing to compare."""
    forecast, member = outlook.forecast, outlook.result.member
    if forecast is None or not member.stock.at:
        return []
    demands, stock = _demands(forecast), member.stock
    if not demands:
        return []
    names = {key: name for key, name in forecast.names.items() if key not in NOT_TRANSPORTABLE | PLAYER_WIDE}
    coming, ordered = _on_the_way(set(demands)), _ordered(member.user)

    def rate(place: str, key: str) -> float:
        return stock.rates_at.get(place, {}).get(key, 0)

    # what is left on each planet after its own next orders; negative: lacking
    left = {
        place: {
            key: there.get(key, 0) + coming[place][key] - demands.get(place, _Demand()).reserve(key, rate(place, key))
            for key in names
        }
        for place, there in stock.at.items()
    }
    # what is on its way cannot be sent on yet
    spare = {
        place: {key: max(floor(min(amount, stock.at[place].get(key, 0))), 0) for key, amount in amounts.items()}
        for place, amounts in left.items()
    }
    gone: dict[str, Counter] = defaultdict(Counter)  # what a planet gives away, by resource key

    def later(place: str, key: str, time: float) -> int:
        """What a planet has left at ``time``, after its own next orders and what it gives away."""
        amount = stock.at[place].get(key, 0) + coming[place][key] + max(rate(place, key), 0) * time
        own = sum(spend.get(key, 0) for _, spend in demands[place].spends) if place in demands else 0
        return max(floor(amount - own - gone[place][key]), 0)

    result = []
    for place, demand in demands.items():
        start = demand.spends[0][0]
        supply = Supply(place, member.planet_name(place), at(forecast.now, start), demand.steps, place in stock.at)
        result.append(supply)
        if not supply.known:
            continue
        transfers: dict[str, Transfer] = {}
        rest = {}
        for key, name in names.items():
            lacking = ceil(round(-left[place][key], 3))
            if lacking <= 0:
                continue
            supply.missing.append((name, lacking))
            sources = [other for other in spare if other != place and spare[other][key] > 0]
            # one flight that brings everything is better than several; then the nearest
            sources.sort(
                key=lambda other: (
                    spare[other][key] < lacking,
                    -spare[other][key] if spare[other][key] < lacking else 0,
                    _distance(other, place),
                )
            )
            for other in sources:
                amount = min(spare[other][key], lacking)
                if amount <= 0:
                    break
                spare[other][key] -= amount
                gone[other][key] += amount
                lacking -= amount
                transfer = transfers.setdefault(other, Transfer(other, member.planet_name(other)))
                transfer.amounts.append((name, amount))
            open_order = min(max(ordered[place][key] - coming[place][key], 0), lacking)
            if open_order:
                supply.ordered.append((name, open_order))
                lacking -= open_order
            made = 0
            for other in stock.at:
                if other != place and made < lacking:
                    amount = min(later(other, key, start), lacking - made)
                    gone[other][key] += amount
                    made += amount
            if made:
                supply.produced.append((name, made))
                lacking -= made
            if lacking:
                rest[key] = lacking
        supply.transfers = list(transfers.values())
        supply.rest = [(names[key], amount) for key, amount in rest.items()]
        supply.order_url = order_link(rest, place, purpose)
    return result

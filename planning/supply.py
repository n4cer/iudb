"""What each planet lacks for its next buildings and ships, and which own planet can send it.

The schedule counts the resources of all planets together, but in the game the planet that builds has
to have them. For every planet of a plan this adds up what starts there within ``HORIZON`` hours, at
least the next order, and compares it with the stock and production of that planet. What is lacking
comes from other own planets, as far as they do not need it for their own next orders: from their
stock, or as soon as they have produced it. The rest has to be ordered.

``logistics.transport`` knows how long the member's ships take. An order whose resources cannot be
there in time starts later than the schedule said; ``supplies`` returns these times for
``forecast.hold``. What comes from others, or flies with ships iudb does not know, counts as in time.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from math import ceil, floor, inf

from economy.models import PLAYER_WIDE
from ingest.parsers.util import parse_coords
from logistics.models import NOT_TRANSPORTABLE
from logistics.transport import UNLOAD, Transporters

from .catalog import Catalog
from .forecast import FAR, RESEARCH, SOON, Forecast, Held, at
from .holdings import MemberState
from .orders import order_link

HORIZON = 24


@dataclass
class Transfer:
    """What an own planet sends in one go."""

    place: str
    name: str
    amounts: list[tuple[str, int]] = field(default_factory=list)  # (resource name, amount)
    ready_at: datetime | None = None  # when it and the ships are there; None: now
    leave_by: datetime | None = None  # to be in time
    hours: float | None = None  # one way; None: no ship known there that can carry it
    arrives_at: datetime | None = None  # if it leaves as soon as it can
    ships: list[tuple[str, int]] = field(default_factory=list)  # (name, count)
    rounds: int = 1  # how often the ships have to fly

    @property
    def urgent(self) -> bool:
        """It has to leave now."""
        return self.hours is not None and self.ready_at is None and self.leave_by is None


@dataclass
class OfferHint:
    """An open offer of another member that has something of what is lacking."""

    offer: object
    amounts: list[tuple[str, int]]
    hours: float | None = None  # one way with the provider's ships; None: not known
    far: bool = False  # in another galaxy


@dataclass
class Helper:
    """Another member who could send something, see ``planning.helpers``."""

    user: object
    place: str
    name: str
    amounts: list[tuple[str, int]] = field(default_factory=list)
    keys: Counter = field(default_factory=Counter)  # the same by resource key
    hours: float | None = None  # one way; None: no ship known there that can carry it
    far: bool = False  # in another galaxy
    seen_at: datetime | None = None  # when the stock was seen


@dataclass
class Supply:
    """One planet and what it lacks. The amounts are (resource name, amount)."""

    place: str
    name: str
    start: datetime | None  # of the first order
    steps: list[str] = field(default_factory=list)
    known: bool = True  # its stock is known
    coming: list[tuple[str, int, datetime]] = field(default_factory=list)  # in the air, and when it can be used
    missing: list[tuple[str, int]] = field(default_factory=list)
    transfers: list[Transfer] = field(default_factory=list)
    ordered: list[tuple[str, int]] = field(default_factory=list)  # part of an open order or a claimed offer
    rest: list[tuple[str, int]] = field(default_factory=list)
    lacking: dict[str, int] = field(default_factory=dict)  # the rest by resource key
    order_url: str = ""  # a new order for the rest
    offers: list[OfferHint] = field(default_factory=list)  # for the rest, only if ``planning.helpers`` looked
    helpers: list[Helper] = field(default_factory=list)


@dataclass
class _Demand:
    steps: list[str] = field(default_factory=list)
    # (hours from now, key of the block in ``Held``, amounts by resource key)
    spends: list[tuple[float, tuple[int, int], dict[str, int]]] = field(default_factory=list)

    def needs(self, key: str) -> list[tuple[float, float]]:
        """(time, what has been spent with the order that starts then)."""
        spent, result = 0.0, []
        for time, _, spend in self.spends:
            spent += spend.get(key, 0)
            if spend.get(key):
                result.append((time, spent))
        return result

    def reserve(self, key: str, rate: float) -> float:
        """How much has to be in stock now to pay everything in time."""
        return max([-rate * HORIZON, 0, *(spent - rate * time for time, spent in self.needs(key))])


@dataclass
class _Load:
    """A transfer while it is worked out, in hours from now."""

    origin: str
    amounts: Counter = field(default_factory=Counter)  # by resource key
    ready: float = 0
    due: float = inf


def _demands(forecast: Forecast) -> dict[str, _Demand]:
    """What starts next on each planet, the planet with the earliest order first."""
    blocks = [
        (block.start, (id(run.step), index), block, run)
        for run in forecast.runs
        if run.lane.kind != RESEARCH and run.lane.place
        for index, block in enumerate(run.blocks)
        if block.start < FAR
    ]
    result: dict[str, _Demand] = {}
    counts: dict[str, Counter] = defaultdict(Counter)
    runs = {}
    for start, key, block, run in sorted(blocks, key=lambda entry: entry[0]):
        place = run.lane.place
        if place in result and start > HORIZON:
            continue
        result.setdefault(place, _Demand()).spends.append((start, key, block.part.spend))
        counts[place][id(run)] += block.part.count
        runs[id(run)] = run
    for place, found in counts.items():
        for key, count in found.items():
            step = runs[key].step
            some = not step.level_to and count < step.count
            title = step.title if not some else f"{count} × {step.item.name}" if count > 1 else step.item.name
            result[place].steps.append(title)
    return result


def _distance(one: str, other: str) -> tuple[int, int, int]:
    a, b = parse_coords(one), parse_coords(other)
    return (abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2])) if a and b else (99, 0, 0)


def _there(need: float, amount: float, rate: float, arrivals: list[tuple[float, float]], time: float) -> float:
    """The first time from ``time`` on at which a planet has what it needs; ``arrivals``: (hours, amount)."""
    points = sorted({time, *(hours for hours, _ in arrivals if hours > time)})
    for index, point in enumerate(points):
        have = amount + rate * point + sum(load for hours, load in arrivals if hours <= point)
        if have >= need - 1.5:  # rounded amounts
            return point
        grown = point + (need - have) / rate if rate > 0 else inf
        if grown < (points[index + 1] if index + 1 < len(points) else inf):
            return grown
    return inf


class Planner:
    def __init__(self, forecast: Forecast, member: MemberState, catalog: Catalog):
        self.now, self.member, self.stock = forecast.now, member, member.stock
        self.names = {k: n for k, n in forecast.names.items() if k not in NOT_TRANSPORTABLE | PLAYER_WIDE}
        self.demands = _demands(forecast)
        self.ships = Transporters(member.have.ships_at, member.traffic, catalog.items)
        self.held: Held = {}
        self.gone: dict[str, Counter] = defaultdict(Counter)  # what a planet gives away, by resource key
        self.spare = {place: {key: self._spare(place, key) for key in self.names} for place in self.stock.at}

    def _coming(self, place: str) -> list:
        return self.member.traffic.cargo.get(place, [])

    def _arriving(self, place: str, key: str) -> list[tuple[float, float]]:
        return [(hours, load[key]) for hours, load in self._coming(place) if load[key]]

    def _rate(self, place: str, key: str) -> float:
        return self.stock.rates_at.get(place, {}).get(key, 0)

    def _amount(self, place: str, key: str) -> float:
        return self.stock.at[place].get(key, 0)

    def _left(self, place: str, key: str) -> float:
        """What a planet has left after its own next orders; negative: lacking."""
        demand = self.demands.get(place, _Demand())
        coming = sum(amount for _, amount in self._arriving(place, key))
        return self._amount(place, key) + coming - demand.reserve(key, self._rate(place, key))

    def _spare(self, place: str, key: str) -> int:
        """What it can send now; what is still in the air cannot be sent on yet."""
        return max(floor(min(self._left(place, key), self._amount(place, key))), 0)

    def _over(self, place: str, key: str) -> float:
        """Its stock without its own next orders and what it gives away; may be negative."""
        needs = self.demands[place].needs(key) if place in self.demands else []
        return self._amount(place, key) - (needs[-1][1] if needs else 0) - self.gone[place][key]

    def _later(self, place: str, key: str, time: float) -> int:
        """What it can send at ``time`` with its production until then."""
        landed = sum(amount for hours, amount in self._arriving(place, key) if hours <= time)
        return max(floor(self._over(place, key) + landed + max(self._rate(place, key), 0) * max(time, 0)), 0)

    def _loads(self, place: str, key: str, lacking: int, start: float) -> tuple[list[_Load], int]:
        """Who sends how much of a resource, and what nobody can send."""
        rate, coming = self._rate(place, key), self._arriving(place, key)
        needs = self.demands[place].needs(key)
        here = self._amount(place, key) + sum(amount for _, amount in coming)
        due = next((time for time, spent in needs if here + rate * time < spent), start)
        last = max(needs, key=lambda need: need[1] - rate * need[0])[0] if needs else start
        trips = {}
        for other in self.stock.at:
            if other != place:
                trips[other] = self.ships.trip(other, place, {key: max(min(lacking, self.spare[other][key]), 1)})

        def rank(other: str) -> tuple:
            """With known ships, then everything in one flight, then the most, then the soonest."""
            trip, spare = trips[other], self.spare[other][key]
            short = -spare if spare < lacking else 0
            return trip is None, short < 0, short, trip.arrives if trip else 0, _distance(other, place)

        loads, wanted = [], lacking
        for other in sorted(trips, key=rank):
            amount = min(self.spare[other][key], wanted)
            if amount > 0:
                self.spare[other][key] -= amount
                self.gone[other][key] += amount
                wanted -= amount
                loads.append(_Load(other, Counter({key: amount}), 0, due))
        wanted -= min(max(self.member.ordered.get(place, Counter())[key] - sum(n for _, n in coming), 0), wanted)
        for in_time in (True, False):  # production that is there in time, then until the order starts
            for other in sorted(trips, key=rank):
                away = trips[other].flight + UNLOAD if trips[other] and in_time else 0
                amount = min(self._later(other, key, last - away), wanted) if last >= away else 0
                if amount <= 0:
                    continue
                if wanted - amount <= 2:  # rounded amounts; nobody flies again for them
                    amount = wanted
                self.gone[other][key] += amount
                wanted -= amount
                short, grows = -self._over(other, key), self._rate(other, key)
                ready = _there(short + 1.5, 0, max(grows, 0), self._arriving(other, key), 0) if short > 0 else 0
                loads.append(_Load(other, Counter({key: amount}), min(ready, last), last))
        return loads, wanted

    def _merge(self, place: str, loads: list[_Load]) -> list[_Load]:
        """One flight per planet for what can leave now, and one for what comes later, or one for all if
        nothing has to wait longer for that."""
        result: list[_Load] = []
        for load in sorted(loads, key=lambda load: load.ready):
            for other in result:
                if other.origin != load.origin:
                    continue
                trip = self.ships.trip(load.origin, place, other.amounts + load.amounts, load.ready)
                takes = trip.arrives - load.ready if trip else 0
                # the same order needs both, so it has to wait for the last one anyway
                together = load.ready - other.ready <= SOON or other.due >= load.due - SOON
                if together or load.ready + takes <= other.due:
                    other.amounts += load.amounts
                    other.ready, other.due = max(other.ready, load.ready), min(other.due, load.due)
                    break
            else:
                result.append(load)
        return sorted(result, key=lambda load: load.due)

    def _moment(self, hours: float) -> datetime | None:
        return at(self.now, hours) if hours > SOON else None

    def _send(self, place: str, load: _Load) -> tuple[Transfer, float]:
        """The flight, and when it is there."""
        name = self.member.planet_name(load.origin)
        amounts = [(self.names[key], amount) for key, amount in load.amounts.items()]
        trip = self.ships.trip(load.origin, place, load.amounts, load.ready)
        if trip is None:
            return Transfer(load.origin, name, amounts, self._moment(load.ready)), load.due
        self.ships.book(trip)
        leave_by = load.due - (trip.arrives - trip.leaves)
        leave_by = leave_by if leave_by > trip.leaves + SOON else trip.leaves
        return (
            Transfer(
                load.origin,
                name,
                amounts,
                self._moment(trip.leaves),
                self._moment(leave_by),
                trip.flight,
                at(self.now, trip.arrives),
                trip.names,
                trip.rounds,
            ),
            trip.arrives,
        )

    def supply(self, place: str, purpose: str) -> Supply:
        demand = self.demands[place]
        start = demand.spends[0][0]
        name = self.member.planet_name(place)
        supply = Supply(place, name, at(self.now, start), demand.steps, place in self.stock.at)
        if not supply.known:
            return supply
        arrivals = {key: self._arriving(place, key) for key in self.names}
        loads, rest = [], {}
        for key, label in self.names.items():
            if demand.needs(key):
                supply.coming += [(label, n, at(self.now, hours)) for hours, n in arrivals[key] if hours > SOON]
            lacking = ceil(round(-self._left(place, key), 3))
            if lacking <= 0:
                continue
            supply.missing.append((label, lacking))
            found, open_amount = self._loads(place, key, lacking, start)
            loads += found
            ordered = lacking - open_amount - sum(load.amounts[key] for load in found)
            if ordered:
                supply.ordered.append((label, ordered))
            if open_amount:
                rest[key] = open_amount
            arrivals[key] = [*arrivals[key], (0, ordered + open_amount)]
        for load in self._merge(place, loads):
            transfer, arrives = self._send(place, load)
            supply.transfers.append(transfer)
            for key, amount in load.amounts.items():
                arrivals[key].append((arrives, amount))
        supply.rest = [(self.names[key], amount) for key, amount in rest.items()]
        supply.lacking = rest
        supply.order_url = order_link(rest, place, purpose)
        self._hold(place, arrivals)
        return supply

    def _hold(self, place: str, arrivals: dict[str, list[tuple[float, float]]]) -> None:
        """Note the orders whose resources are not on the planet in time."""
        spent: Counter = Counter()
        for time, block, spend in self.demands[place].spends:
            latest = time
            for key, amount in spend.items():
                if key not in self.names or not amount:
                    continue
                spent[key] += amount
                rate = max(self._rate(place, key), 0)
                there = _there(spent[key], self._amount(place, key), rate, arrivals[key], time)
                latest = max(latest, there) if there < FAR else latest
            if latest > time + SOON:
                self.held[block] = latest


def supplies(forecast: Forecast, member: MemberState, catalog: Catalog, purpose: str = "") -> tuple[list[Supply], Held]:
    """The planets of the plan on which something is built next, soonest first, and the orders that
    have to wait for a transport. Nothing without a known stock of any planet."""
    if not member.stock.at:
        return [], {}
    planner = Planner(forecast, member, catalog)
    return [planner.supply(place, purpose) for place in planner.demands], planner.held

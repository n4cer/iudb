"""What a member has and builds, as far as pasted pages show it."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from economy.models import PLAYER_WIDE, PlanetStatus, player_amounts
from fleet.models import ShipStock, Yard
from logistics.models import Offer, OfferClaim, Order, OrderLine
from logistics.transport import Traffic, traffic_of
from techtree.costs import government_factors, governments_of
from techtree.models import MemberPlanet, MemberResearch, OwnedTech

from .catalog import POPULATION
from .production import Bonus, Yields, bonuses, densities

# A stock is worked out for now from its last page, but not further ahead than this.
MAX_AGE_HOURS = 72


def place_key(planet: str) -> str:
    return planet.strip().casefold()


def planet_place(planet: MemberPlanet) -> str:
    """The place of an own planet; its coordinates may not be known yet."""
    return planet.coords or f"#{planet.game_id}"


@dataclass
class Holdings:
    """Counts by item id, for all planets together and by place (coordinates, see ``place_key``)."""

    owned: set[int] = field(default_factory=set)
    counts: Counter = field(default_factory=Counter)
    counted: set[int] = field(default_factory=set)  # owned items whose total is known
    at: dict[str, Counter] = field(default_factory=dict)  # only places whose buildings are known
    running: dict[str, Counter] = field(default_factory=dict)
    ships_at: dict[str, Counter] = field(default_factory=dict)
    researching: int | None = None  # the running research

    def running_total(self) -> Counter:
        return sum(self.running.values(), Counter())


def _planet_counts(planet: MemberPlanet, now: datetime) -> tuple[Counter, Counter]:
    """(finished, under construction). The queue tells when a building is done, so one that
    finished after the building list was sent counts as finished."""
    done, running = Counter(), Counter()
    listed = Counter()
    for building in planet.buildings.all():
        if building.item_id:
            done[building.item_id] += building.count
            listed[building.item_id] += building.in_progress
    seen = planet.buildings_seen_at
    finished = Counter()
    for entry in planet.constructions.all():
        if not entry.item_id or entry.completes_at is None:
            continue
        if entry.completes_at > now:
            running[entry.item_id] += 1
        elif seen is not None and entry.completes_at > seen:
            finished[entry.item_id] += 1
    if seen and (planet.queue_seen_at is None or seen > planet.queue_seen_at):
        # the building list is newer: it may show orders the stored queue does not have yet
        for item_id, count in listed.items():
            running[item_id] = max(running[item_id], count - finished[item_id])
    return done + finished, +running


def holdings_of(users, now: datetime, planets: dict[int, list[MemberPlanet]]) -> dict[int, Holdings]:
    """Holdings by user id, loaded with the same few queries for any number of members. ``planets``:
    their planets by user id, with buildings and constructions."""
    marks, ships = defaultdict(list), defaultdict(list)
    for mark in OwnedTech.objects.filter(user__in=users):
        marks[mark.user_id].append(mark)
    stocks = ShipStock.objects.filter(snapshot__user__in=users, item__isnull=False).select_related("snapshot")
    for ship in stocks:
        ships[ship.snapshot.user_id].append(ship)
    return {user.pk: _holdings(marks[user.pk], planets[user.pk], ships[user.pk], now) for user in users}


def _holdings(marks: list, planets: list, ships: list, now: datetime) -> Holdings:
    result = Holdings(owned={mark.item_id for mark in marks})
    summed = Counter()
    for planet in planets:
        done, running = _planet_counts(planet, now)
        key = planet_place(planet)
        result.running[key] = running
        if planet.buildings_seen_at:
            result.at[key] = done
            summed += done
            result.owned |= set(done)
    # a copy without the hidden buildings does not tell the total
    seen = [None if planet.buildings_hidden else planet.buildings_seen_at for planet in planets]
    complete_since = min(seen) if seen and all(seen) else None
    for mark in marks:
        if mark.count is None:
            if summed[mark.item_id]:
                result.counts[mark.item_id] = summed[mark.item_id]
            continue
        # the total from the building JSON, unless every planet's own list is newer
        newer = complete_since is not None and (mark.counted_at is None or complete_since > mark.counted_at)
        result.counts[mark.item_id] = summed[mark.item_id] if newer else max(mark.count, summed[mark.item_id])
        result.counted.add(mark.item_id)
    for item_id, count in summed.items():
        result.counts.setdefault(item_id, count)
    if complete_since is not None:
        result.counted |= set(summed)

    # What the member owns, but no planet lists, is among the buildings a copy did not show.
    for planet in planets:
        if planet.buildings_hidden and planet.buildings_seen_at:
            place = result.at[planet_place(planet)]
            for mark in marks:
                if not summed[mark.item_id]:
                    place[mark.item_id] = 1

    for ship in ships:
        result.ships_at.setdefault(ship.snapshot.coords, Counter())[ship.item_id] += ship.count
    return result


@dataclass
class Stock:
    amounts: dict[str, float] = field(default_factory=dict)
    per_hour: dict[str, float] = field(default_factory=dict)
    storage: dict[str, dict[str, float]] = field(default_factory=dict)  # coordinates -> resource key -> room
    at: dict[str, dict[str, float]] = field(default_factory=dict)  # coordinates -> resource key -> amount
    rates_at: dict[str, dict[str, float]] = field(default_factory=dict)  # coordinates -> resource key -> per hour
    research_at: dict[str, float] = field(default_factory=dict)  # coordinates -> research points per hour
    seen: dict[str, datetime] = field(default_factory=dict)  # coordinates -> when the page was sent
    oldest: datetime | None = None
    planets: int = 0


def _amount_now(values: dict, hours: float) -> float:
    """What a stock has grown to since its page was sent. Most likely nobody was in the game since
    then, or there would be a newer page. A full storage takes nothing more."""
    amount, per_hour = values["amount"], values.get("per_hour") or 0
    grown = amount + int(per_hour * min(hours, MAX_AGE_HOURS))
    if per_hour > 0 and values.get("storage") and not values.get("unlimited"):
        grown = min(grown, max(values["storage"], amount))
    return max(grown, 0)


def _stock(statuses: list[PlanetStatus], now: datetime) -> Stock:
    """Resources and production of all planets together, from the newest snapshot of each."""
    result = Stock(planets=len(statuses), oldest=min((s.seen_at for s in statuses), default=None))
    for status in statuses:
        here, room = result.at.setdefault(status.coords, {}), result.storage.setdefault(status.coords, {})
        result.seen[status.coords] = status.seen_at
        if status.fp_planet_per_hour is not None:
            result.research_at[status.coords] = status.fp_planet_per_hour
        hours = max((now - status.seen_at).total_seconds() / 3600, 0)
        for key, values in status.resources.items():
            if key == POPULATION:
                continue  # only the free population counts, see below
            if values.get("amount") is not None and key not in PLAYER_WIDE:
                here[key] = _amount_now(values, hours)
                result.amounts[key] = result.amounts.get(key, 0) + here[key]
            if values.get("per_hour") is not None:
                result.per_hour[key] = result.per_hour.get(key, 0) + values["per_hour"]
                result.rates_at.setdefault(status.coords, {})[key] = values["per_hour"]
            if values.get("storage") and not values.get("unlimited"):
                room[key] = values["storage"]
        if status.population_free is not None:
            result.amounts[POPULATION] = result.amounts.get(POPULATION, 0) + status.population_free
    for key in PLAYER_WIDE:
        amounts = player_amounts(statuses, key)
        if amounts:
            result.amounts[key] = sum(amounts)
    return result


@dataclass
class MemberState:
    """Everything the planning knows about a member at one time."""

    user: object
    now: datetime
    have: Holdings = field(default_factory=Holdings)
    stock: Stock = field(default_factory=Stock)
    rate: float | None = None  # research points per hour
    factors: dict = field(default_factory=dict)  # item id -> CostFactor
    yields: Yields = field(default_factory=Yields)  # what new buildings bring
    planets: list[MemberPlanet] = field(default_factory=list)
    research: MemberResearch | None = None  # only while it runs
    yard_slots: dict[str, int] = field(default_factory=dict)  # place -> ships built at the same time
    traffic: Traffic = field(default_factory=Traffic)
    ordered: dict[str, Counter] = field(default_factory=dict)  # target -> open orders and claims

    def planet_name(self, place: str) -> str:
        """The name of an own planet, or the place itself."""
        return next((planet.name for planet in self.planets if planet.name and planet_place(planet) == place), place)


def _add_research(state: MemberState, research: MemberResearch | None) -> None:
    """The running research. After its time it counts as done, until a newer page says otherwise."""
    if research is None or research.item_id is None:
        return
    state.rate = state.rate or research.fp_per_hour
    if research.item_id in state.have.owned:
        return
    end = research.ends_at(state.rate)
    if end is not None and end <= state.now:
        state.have.owned.add(research.item_id)
    else:
        state.research, state.have.researching = research, research.item_id


def _ordered(users) -> dict[int, dict[str, Counter]]:
    """What is still open in the members' orders, and what they claimed of offers and was not sent yet,
    by user id, target and resource key."""
    lines = OrderLine.objects.with_delivered().filter(
        order__requester__in=users, order__status=Order.Status.OPEN, resource__isnull=False
    )
    result = {user.pk: defaultdict(Counter) for user in users}
    for line in lines.select_related("order", "resource"):
        result[line.order.requester_id][line.order.coords][line.resource.key] += line.remaining
    claims = OfferClaim.objects.filter(claimer__in=users, sent_at__isnull=True, line__resource__isnull=False)
    for claim in claims.exclude(line__offer__status=Offer.Status.CANCELLED).select_related("line__resource"):
        result[claim.claimer_id][claim.coords][claim.line.resource.key] += claim.quantity
    return result


def member_states(users, now: datetime) -> dict[int, MemberState]:
    """The state of each member by user id, with the same number of queries for one member or many."""
    users = list(users)
    planets = defaultdict(list)
    for planet in MemberPlanet.objects.filter(user__in=users).prefetch_related("buildings", "constructions"):
        planets[planet.user_id].append(planet)
    have = holdings_of(users, now, planets)
    statuses: dict[int, list[PlanetStatus]] = {user.pk: [] for user in users}
    for status in PlanetStatus.objects.filter(user__in=users, is_latest=True):
        statuses[status.user_id].append(status)
    slots = defaultdict(int)
    for user_id, planet_id, count in Yard.objects.filter(snapshot__user__in=users).values_list(
        "snapshot__user", "planet_game_id", "slots"
    ):
        slots[user_id, planet_id] += count or 0
    rates = PlanetStatus.research_rates(users, statuses)
    governments = governments_of(users)
    factors = {info.key: {} for info in governments.values()}
    for key in factors:
        factors[key] = government_factors(key)
    keys = {user_id: info.key for user_id, info in governments.items()}
    bonus, density = bonuses(keys.values()), densities(statuses)
    traffic = traffic_of(
        {pk: {status.coords: status.seen_at for status in found} for pk, found in statuses.items()}, now
    )
    ordered = _ordered(users)
    states = {
        user.pk: MemberState(
            user,
            now,
            have[user.pk],
            _stock(statuses[user.pk], now),
            rates.get(user.pk),
            factors[governments[user.pk].key] if user.pk in governments else {},
            planets=planets[user.pk],
            yields=Yields(bonus.get(keys.get(user.pk), Bonus()), density[user.pk]),
            yard_slots={
                planet_place(p): slots[user.pk, p.game_id]
                for p in planets[user.pk]
                if p.game_id and slots[user.pk, p.game_id]
            },
            traffic=traffic[user.pk],
            ordered=ordered[user.pk],
        )
        for user in users
    }
    for research in MemberResearch.objects.filter(user__in=users).select_related("item"):
        _add_research(states[research.user_id], research)
    return states


def member_state(user, now: datetime) -> MemberState:
    return member_states([user], now)[user.pk]

"""How long an offer flies to the planets of the member who looks at it.

Resources fly with what the provider has standing on (or returning to) the planet of the offer; ships
that are offered fly on their own. The slowest part decides.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime

from fleet.models import ShipStock
from ingest.parsers.util import parse_coords
from techtree.models import MemberPlanet, TechItem

from .models import Offer
from .transport import Transporters, one_way, traffic_of


@dataclass
class OfferFlight:
    place: str
    name: str
    hours: float | None = None  # one way; None: not known
    rounds: int = 1  # flights needed for everything that is still free
    far: bool = False  # in another galaxy


def _targets(user) -> list[tuple[str, str]]:
    """(coordinates, name) of the member's planets."""
    planets = MemberPlanet.objects.filter(user=user, galaxy__isnull=False)
    found = {planet.coords: planet.name or planet.coords for planet in planets if planet.coords}
    home = parse_coords(user.home_planet)
    if home:
        found.setdefault("{}:{}:{}".format(*home), user.home_planet)
    return list(found.items())


def _flight(offer: Offer, ships: Transporters, place: str, name: str) -> OfferFlight:
    result = OfferFlight(place, name, far=place.split(":")[0] != offer.coords.split(":")[0])
    lines = [line for line in offer.lines.all() if line.remaining]
    cargo = {line.resource.key: line.remaining for line in lines if line.resource_id}
    parts = [one_way(offer.coords, place, line.ship) for line in lines if line.ship_id]
    if cargo:
        trip = ships.trip(offer.coords, place, cargo)
        parts.append(trip.flight if trip else None)
        result.rounds = trip.rounds if trip else 1
    if parts and None not in parts:
        result.hours = max(parts)
    return result


def offer_flights(offers, user, now: datetime) -> dict[int, list[OfferFlight]]:
    """By offer id: the flights to each of the user's planets, the shortest first. Only for open offers of
    others, and for those who may see the members' ships. ``offers`` with their lines loaded."""
    offers = [offer for offer in offers if offer.is_open and offer.provider_id != user.pk]
    targets = _targets(user) if offers and user.can_see_economy else []
    if not targets:
        return {}
    providers = {offer.provider_id for offer in offers}
    there: dict[int, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    stocks = ShipStock.objects.filter(snapshot__user__in=providers, item__isnull=False).select_related("snapshot")
    for ship in stocks:
        there[ship.snapshot.user_id][ship.snapshot.coords][ship.item_id] += ship.count
    traffic = traffic_of({pk: {} for pk in providers}, now)
    items = {item.pk: item for item in TechItem.objects.filter(kind=TechItem.Kind.SHIP).defer("description")}
    ships = {pk: Transporters(there[pk], traffic[pk], items) for pk in providers}
    result = {}
    for offer in offers:
        found = [_flight(offer, ships[offer.provider_id], place, name) for place, name in targets]
        result[offer.pk] = sorted(found, key=lambda f: (f.hours is None, f.hours or 0, f.far, f.name))
    return result

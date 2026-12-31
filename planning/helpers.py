"""Who else in the alliance could send what a plan's planets lack and no own planet has.

Open offers come first, because their members want to give something away. Then the stocks of the other
members, which every member sees on the economy page anyway. What a member needs for the next orders of
their own plan is left out, but nobody learns of it: plans are private, so only the amount that is of
use here is named. Nothing is reserved, the member still has to ask or to order.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from django.db.models import Prefetch
from django.utils import timezone

from accounts.models import Absence
from logistics.models import Offer, OfferClaim, OfferLine
from logistics.transport import Transporters

from .catalog import Catalog
from .holdings import MAX_AGE_HOURS, member_states
from .outlook import Outlook, active_outlooks
from .supply import Helper, OfferHint, Planner, Supply
from .team import team_members

MAX_HELPERS = 3  # per planet and resource
MIN_SHARE = 0.1  # of what is lacking; less is not worth a flight


def _open_offers(user) -> list[Offer]:
    """The open offers of others, oldest first, each line with what is left of it."""
    lines = OfferLine.objects.with_claimed().filter(resource__isnull=False).select_related("resource")
    offers = Offer.objects.filter(status=Offer.Status.OPEN, provider__is_active=True).exclude(provider=user)
    return list(offers.select_related("provider").prefetch_related(Prefetch("lines", lines)).order_by("created_at"))


def _promised(users, offers: list[Offer]) -> Counter:
    """What members have offered or promised already, by (user id, coordinates, resource key)."""
    result: Counter = Counter()
    for offer in offers:
        for line in offer.lines.all():
            result[offer.provider_id, offer.coords, line.resource.key] += line.remaining
    claims = OfferClaim.objects.filter(
        line__offer__provider__in=users, line__resource__isnull=False, sent_at__isnull=True
    )
    for claim in claims.exclude(line__offer__status=Offer.Status.CANCELLED).select_related(
        "line__offer", "line__resource"
    ):
        offer = claim.line.offer
        result[offer.provider_id, offer.coords, claim.line.resource.key] += claim.quantity
    return result


def _far(one: str, other: str) -> bool:
    """In another galaxy."""
    return one.split(":")[0] != other.split(":")[0]


def _useful(there: Counter, need: Counter) -> dict[str, int]:
    return {key: min(there[key], need[key]) for key in need if there[key] > 0 and need[key] > 0}


def _add_offers(
    supplies: list[Supply], offers: list[Offer], ships: dict[int, Transporters], names: dict[str, str]
) -> dict[str, Counter]:
    """Put the offers on the planets, those with the shortest flight first, and return what is still
    lacking by planet. ``ships``: of the providers by user id."""
    left = {offer.pk: Counter({line.resource.key: line.remaining for line in offer.lines.all()}) for offer in offers}
    wanted = {}
    for supply in supplies:
        need = wanted[supply.place] = Counter(supply.lacking)
        found = []
        for offer in offers:
            if amounts := _useful(left[offer.pk], need):
                trip = ships[offer.provider_id].trip(offer.coords, supply.place, amounts)
                rank = (_far(offer.coords, supply.place), trip is None, trip.flight if trip else 0, offer.pk)
                found.append((rank, offer))
        for (far, *_), offer in sorted(found, key=lambda entry: entry[0]):
            if amounts := _useful(left[offer.pk], need):  # less than before if another one brings a part
                left[offer.pk].subtract(amounts)
                need.subtract(amounts)
                trip = ships[offer.provider_id].trip(offer.coords, supply.place, amounts)
                loads = [(names[key], amount) for key, amount in amounts.items()]
                supply.offers.append(OfferHint(offer, loads, trip.flight if trip else None, far))
    return wanted


def add_helpers(outlook: Outlook, catalog: Catalog, now: datetime) -> None:
    """Name offers and members for what is left to order. Loads the other members only if needed."""
    supplies = [supply for supply in outlook.supplies if supply.lacking]
    if not supplies:
        return
    user, names = outlook.result.member.user, outlook.forecast.names
    offers = _open_offers(user)
    today = timezone.localdate(now)
    away = set(Absence.objects.filter(start__lte=today, end__gte=today).values_list("user_id", flat=True))
    users = {other.pk: other for other in team_members() if other.pk != user.pk}
    states = member_states({**{offer.provider_id: offer.provider for offer in offers}, **users}.values(), now)
    ships = {pk: Transporters(state.have.ships_at, state.traffic, catalog.items) for pk, state in states.items()}
    wanted = _add_offers(supplies, offers, ships, names)
    if not any(amount > 0 for need in wanted.values() for amount in need.values()):
        return
    states = {pk: state for pk, state in states.items() if pk in users and pk not in away}
    outlooks = active_outlooks(states, catalog, now)
    promised = _promised(list(states), offers)
    spare: Counter = Counter()  # by (user id, coordinates, resource key)
    for pk, state in states.items():
        for place, amounts in Planner(outlooks[pk].forecast, state, catalog).spare.items():
            if now - state.stock.seen[place] <= timedelta(hours=MAX_AGE_HOURS):
                for key, amount in amounts.items():
                    spare[pk, place, key] = amount - promised[pk, place, key]
    for supply in supplies:
        found: dict[tuple[int, str], Helper] = {}
        for key, need in wanted[supply.place].items():
            sources = []
            for (pk, place, other), amount in spare.items():
                if other != key or need <= 0 or min(amount, need) < max(need * MIN_SHARE, 1):
                    continue
                trip = ships[pk].trip(place, supply.place, {key: min(amount, need)})
                short = max(need - amount, 0)
                sources.append((trip is None, short, trip.arrives if trip else 0, users[pk].username, place, pk))
            for _, _, _, _, place, pk in sorted(sources)[:MAX_HELPERS]:
                amount = min(spare[pk, place, key], need)
                if amount <= 0:
                    break
                spare[pk, place, key] -= amount
                need -= amount
                helper = found.setdefault((pk, place), Helper(users[pk], place, states[pk].planet_name(place)))
                helper.keys[key] += amount
        for (pk, place), helper in found.items():
            helper.amounts = [(names[key], amount) for key, amount in helper.keys.items()]
            helper.seen_at = states[pk].stock.seen[place]
            trip = ships[pk].trip(place, supply.place, helper.keys)
            helper.hours, helper.far = trip.flight if trip else None, _far(place, supply.place)
        supply.helpers = list(found.values())

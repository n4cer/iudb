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


def _add_offers(supplies: list[Supply], offers: list[Offer], names: dict[str, str]) -> dict[str, Counter]:
    """Put the offers on the planets, and return what is still lacking by planet."""
    left = {offer.pk: Counter({line.resource.key: line.remaining for line in offer.lines.all()}) for offer in offers}
    wanted = {}
    for supply in supplies:
        need = wanted[supply.place] = Counter(supply.lacking)
        for offer in offers:
            amounts = {
                key: min(left[offer.pk][key], need[key]) for key in need if left[offer.pk][key] and need[key] > 0
            }
            if amounts:
                left[offer.pk].subtract(amounts)
                need.subtract(amounts)
                supply.offers.append(OfferHint(offer, [(names[key], amount) for key, amount in amounts.items()]))
    return wanted


def add_helpers(outlook: Outlook, catalog: Catalog, now: datetime) -> None:
    """Name offers and members for what is left to order. Loads the other members only if needed."""
    supplies = [supply for supply in outlook.supplies if supply.lacking]
    if not supplies:
        return
    user, names = outlook.result.member.user, outlook.forecast.names
    offers = _open_offers(user)
    wanted = _add_offers(supplies, offers, names)
    if not any(amount > 0 for need in wanted.values() for amount in need.values()):
        return
    today = timezone.localdate(now)
    away = set(Absence.objects.filter(start__lte=today, end__gte=today).values_list("user_id", flat=True))
    users = {other.pk: other for other in team_members() if other.pk != user.pk and other.pk not in away}
    states = member_states(users.values(), now)
    outlooks = active_outlooks(states, catalog, now)
    promised = _promised(list(users), offers)
    spare: Counter = Counter()  # by (user id, coordinates, resource key)
    planners = {}
    for pk, state in states.items():
        planners[pk] = planner = Planner(outlooks[pk].forecast, state, catalog)
        for place, amounts in planner.spare.items():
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
                trip = planners[pk].ships.trip(place, supply.place, {key: min(amount, need)})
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
            trip = planners[pk].ships.trip(place, supply.place, helper.keys)
            helper.hours = trip.flight if trip else None
        supply.helpers = list(found.values())

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.utils import timezone

from ingest.handlers import Outcome, handles
from techtree.models import Resource, TechItem

from .models import Delivery, Offer, OfferClaim, Order, Transfer, TransferItem, TransferShip

# The parser whose report times are exact moments. A copied page shows the clock of the member's device.
EXACT_TIME_PARSER = "api_fleet_reports"
# Whole hours that the clocks of two devices can be apart because of their time zones.
CLOCK_OFFSETS = [timedelta(hours=hours) for hours in range(-14, 15) if hours]


def _user(name: str):
    return get_user_model().objects.filter(username__iexact=name.strip(), is_active=True).first()


def _coords(value) -> str:
    return "{}:{}:{}".format(*value)


def line_key(line) -> tuple[str, int]:
    """Key of a resource or ship in the amounts a transfer carried."""
    return ("ship", line.ship_id) if line.ship_id else ("resource", line.resource_id)


def carried(transfer: Transfer) -> dict[tuple[str, int], int]:
    """What a transfer handed over: delivered resources and ships of a known type."""
    available = {("resource", item.resource_id): item.delivered for item in transfer.items.all()}
    for ship in transfer.ships.all():  # .all() so a prefetch in the transfer list is used
        if ship.ship_id:
            key = ("ship", ship.ship_id)
            available[key] = available.get(key, 0) + ship.count
    return available


def unassigned(transfer: Transfer) -> dict[tuple[str, int], int]:
    """What a transfer handed over that no delivery or claim booked yet (only amounts above 0)."""
    available = carried(transfer)
    for booking in [*transfer.deliveries.all(), *transfer.claims.all()]:
        key = line_key(booking.line)
        if key in available:
            available[key] -= booking.quantity
    return {key: amount for key, amount in available.items() if amount > 0}


def is_own(transfer: Transfer) -> bool:
    """A transport between one's own planets: it supplies nobody, so it settles no order or claim."""
    return transfer.sender_name.casefold() == transfer.receiver_name.casefold()


def book_on_order(order: Order, transfer: Transfer, available: dict[tuple[str, int], int]) -> list[str]:
    """Book what the order still needs out of ``available`` as deliveries by the transfer's sender,
    linked to the transfer; returns the booked items. Uses up ``available``."""
    booked = []
    for line in order.lines.with_delivered().select_related("resource", "ship"):
        key = line_key(line)
        quantity = min(available.get(key, 0), line.remaining)
        if quantity > 0:
            available[key] -= quantity
            Delivery.objects.create(line=line, supplier=transfer.sender, quantity=quantity, transfer=transfer)
            booked.append(f"{quantity} {line.item}")
    if booked:
        order.refresh_status()
    return booked


def open_orders_for(transfer: Transfer):
    """Open orders of the receiver at the target planet, oldest first."""
    galaxy, system, position = (int(part) for part in transfer.target.split(":"))
    return Order.objects.filter(
        status=Order.Status.OPEN, requester=transfer.receiver, galaxy=galaxy, system=system, position=position
    ).order_by("created_at", "pk")


def match_transfer(transfer: Transfer) -> str:
    """Book a transport or ship hand-over on offer claims and orders it fulfils; returns a message suffix.

    Runs once per transfer (``matched_at``), so a booking a member deleted on purpose is not
    made again by ``reparse``. Claims come first: they name the sender as provider, so they are
    the more specific match. Then deliveries the sender booked by hand get the report; what is
    left goes to an order of the receiver. Offers and orders made after the report are left
    alone: an old report pasted late did not supply them. A transport between one's own planets
    books nothing.
    """
    if transfer.matched_at is not None:
        return ""
    transfer.matched_at = timezone.now()
    transfer.save(update_fields=["matched_at"])
    if transfer.sender is None or transfer.receiver is None or is_own(transfer):
        return ""
    available = carried(transfer)
    return match_claims(transfer, available) + link_deliveries(transfer, available) + match_orders(transfer, available)


def match_claims(transfer: Transfer, available: dict[tuple[str, int], int]) -> str:
    """Mark the receiver's unsent claims on the sender's offers for the target planet as sent,
    oldest first, if the transport carried their full quantity. Uses up ``available``. As in
    ``link_claims`` only reports since the offer was made count.

    A claim someone marked as sent by hand before the report was pasted has no transfer yet: it
    gets this one, with the time of the report, so a ship in it counts in the rankings."""
    galaxy, system, position = (int(part) for part in transfer.target.split(":"))
    claims = (
        OfferClaim.objects.select_for_update()
        .filter(
            Q(sent_at__isnull=True) | Q(transfer__isnull=True),
            claimer=transfer.receiver,
            line__offer__provider=transfer.sender,
            line__offer__created_at__lte=transfer.sent_at,
            galaxy=galaxy,
            system=system,
            position=position,
        )
        .exclude(line__offer__status=Offer.Status.CANCELLED)
        # No select_related on the nullable resource/ship: PostgreSQL refuses FOR UPDATE on outer joins.
        .select_related("line__offer")
        .order_by("created_at", "pk")
    )
    marked, linked, offers = [], [], set()
    for claim in claims:
        key = line_key(claim.line)
        if available.get(key, 0) >= claim.quantity:
            available[key] -= claim.quantity
            (linked if claim.sent_at else marked).append(f"{claim.quantity} {claim.line.item}")
            claim.sent_at, claim.transfer = transfer.sent_at, transfer
            claim.save(update_fields=["sent_at", "transfer"])
            offers.add(claim.line.offer_id)
    if not offers:
        return ""
    numbers = ", ".join(f"#{pk}" for pk in sorted(offers))
    message = f" Annahmen zu Angebot {numbers}"
    parts = []
    if marked:
        parts.append(f" als verschickt markiert: {', '.join(marked)}")
    if linked:
        parts.append(f" mit dem Bericht verknüpft (schon als verschickt markiert): {', '.join(linked)}")
    return message + ";".join(parts) + "."


def link_claims(offer: Offer, claims: list[OfferClaim]) -> None:
    """Give new claims on ``offer`` the report of a transport that was pasted before them.

    Reports are matched only once, when they are pasted (``match_transfer``), so a claim made
    afterwards would stay unsent and a ship in it would never count in the rankings. Only reports
    since the offer was made count, with the full quantity not booked elsewhere, oldest first."""
    for claim in claims:
        reports = (
            Transfer.objects.select_for_update()
            .filter(
                sender=offer.provider_id, receiver=claim.claimer_id, target=claim.coords, sent_at__gte=offer.created_at
            )
            .order_by("sent_at", "pk")
        )
        for transfer in reports:
            if not is_own(transfer) and unassigned(transfer).get(line_key(claim.line), 0) >= claim.quantity:
                claim.sent_at, claim.transfer = transfer.sent_at, transfer
                claim.save(update_fields=["sent_at", "transfer"])
                break


def link_deliveries(transfer: Transfer, available: dict[tuple[str, int], int]) -> str:
    """Give this report to deliveries the sender booked by hand on the receiver's orders at the
    target planet before it was pasted, oldest first, if it carried their full quantity.

    Without this the report would book the same goods a second time on a still open order, and
    a ship booked by hand would never count in the rankings. Uses up ``available``."""
    galaxy, system, position = (int(part) for part in transfer.target.split(":"))
    deliveries = (
        Delivery.objects.select_for_update()
        .filter(
            transfer__isnull=True,
            supplier=transfer.sender,
            line__order__requester=transfer.receiver,
            line__order__galaxy=galaxy,
            line__order__system=system,
            line__order__position=position,
            line__order__created_at__lte=transfer.sent_at,
        )
        .exclude(line__order__status=Order.Status.CANCELLED)
        .select_related("line")  # not the nullable resource/ship, see match_claims
        .order_by("created_at", "pk")
    )
    linked, orders = [], set()
    for delivery in deliveries:
        key = line_key(delivery.line)
        if available.get(key, 0) >= delivery.quantity:
            available[key] -= delivery.quantity
            delivery.transfer = transfer
            delivery.save(update_fields=["transfer"])
            linked.append(f"{delivery.quantity} {delivery.line.item}")
            orders.add(delivery.line.order_id)
    if not linked:
        return ""
    numbers = ", ".join(f"#{pk}" for pk in sorted(orders))
    return f" Von Hand gemeldete Lieferungen zu Bestellung {numbers} mit dem Bericht verknüpft: {', '.join(linked)}."


def match_orders(transfer: Transfer, available: dict[tuple[str, int], int]) -> str:
    """Book what is left of a transport as deliveries on the orders of the receiver at the target
    planet that are open and were made before the report, oldest first: what the oldest does not
    need goes on to the next one."""
    parts = []
    for order in open_orders_for(transfer).filter(created_at__lte=transfer.sent_at).select_for_update():
        booked = book_on_order(order, transfer, available)
        if booked:
            parts.append(f"#{order.pk}: {', '.join(booked)}")
    if not parts:
        return ""
    return f" Als Lieferung gebucht auf Bestellung {'; '.join(parts)}."


def _has_exact_time(paste) -> bool:
    return paste is not None and paste.parser_key == EXACT_TIME_PARSER


def _same_report(key: dict, amounts: dict[int, dict], ships: dict[str, dict], paste) -> Transfer | None:
    """The same report stored with another clock: the game shows report times in the time zone of
    the device, so a copy from a device abroad is whole hours off.

    Route, players, minute, second and everything handed over must be equal. Two reports with
    exact times are never the same one."""
    goods = {pk: values["delivered"] for pk, values in amounts.items() if values["delivered"]}
    counts = {name: values["count"] for name, values in ships.items()}
    route = {field: value for field, value in key.items() if field != "sent_at"}
    candidates = (
        Transfer.objects.filter(**route, sent_at__in=[key["sent_at"] + offset for offset in CLOCK_OFFSETS])
        .select_related("paste")
        .prefetch_related("items", "ships")
        .order_by("pk")
    )
    for transfer in candidates:
        if _has_exact_time(paste) and _has_exact_time(transfer.paste):
            continue
        if goods == {item.resource_id: item.delivered for item in transfer.items.all() if item.delivered} and (
            counts == {ship.ship_name: ship.count for ship in transfer.ships.all()}
        ):
            return transfer
    return None


def _correct_time(transfer: Transfer, sent_at, paste) -> None:
    """Take over the exact time of a report first stored from a copy, also for its claims."""
    transfer.claims.filter(sent_at=transfer.sent_at).update(sent_at=sent_at)
    transfer.sent_at, transfer.paste = sent_at, paste
    transfer.save(update_fields=["sent_at", "paste"])


@handles("transport")
def save_transport(record, paste):
    data = record.data
    if data.get("failed"):
        # the ships flew back: no transfer, nothing to book on orders, claims or rankings
        reason = data.get("failure_reason") or data.get("status") or ""
        return Outcome("skipped", f"Schiffsübergabe gescheitert: {reason} Nichts gebucht.".replace("  ", " "))
    amounts: dict[int, dict] = {}
    for cargo in data["cargo"]:
        resource = Resource.for_name(cargo["resource"])
        entry = amounts.setdefault(resource.pk, {"delivered": 0, "expired": 0, "returned": 0})
        for field in entry:
            entry[field] += cargo[field]
    ships = _ship_counts(data.get("ships", []))
    key = {
        "sent_at": data["sent_at"],
        "sender_name": data["sender"][:100],
        "receiver_name": data["receiver"][:100],
        "start": _coords(data["start"]),
        "target": _coords(data["target"]),
    }
    transfer = Transfer.objects.filter(**key).first()
    corrected = False
    if transfer is None and (transfer := _same_report(key, amounts, ships, paste)) and _has_exact_time(paste):
        _correct_time(transfer, key["sent_at"], paste)
        corrected = True
    created = transfer is None
    if created:
        transfer = Transfer.objects.create(**key, paste=paste)
    transfer.sender = _user(key["sender_name"])
    transfer.receiver = _user(key["receiver_name"])
    transfer.status_text = data.get("status", "")[:100]
    transfer.save(update_fields=["sender", "receiver", "status_text"])

    changed = created or corrected
    for resource_id, values in amounts.items():
        _, item_created = TransferItem.objects.update_or_create(
            transfer=transfer, resource_id=resource_id, defaults=values
        )
        changed = changed or item_created
    TransferItem.objects.filter(transfer=transfer).exclude(resource_id__in=amounts).delete()
    changed = _save_ships(transfer, ships) or changed

    noun = "Schiffsübergabe" if "ships" in data else "Transport"
    message = f"{noun} {transfer}" + match_transfer(transfer)
    if created:
        return Outcome("created", message)
    return Outcome("duplicate" if not changed else "updated", message)


def _ship_counts(ships: list[dict]) -> dict[str, dict]:
    """Number and crew per ship name of a ship transfer report."""
    counts: dict[str, dict] = {}
    for ship in ships:
        # the game API names ships by game id; use the German name so a report pasted as text and
        # sent as JSON stays the same row
        name, _ = TechItem.find_ship(ship["name"], ship.get("game_id") or "")
        entry = counts.setdefault(name[:150], {"count": 0, "crew": 0})
        entry["count"] += ship["count"]
        entry["crew"] += ship["crew"]
    return counts


def _save_ships(transfer: Transfer, counts: dict[str, dict]) -> bool:
    """Store the ships of a ship transfer report; True if something changed."""
    changed = False
    for name, values in counts.items():
        row, created = TransferShip.objects.get_or_create(transfer=transfer, ship_name=name, defaults=values)
        item = row.ship or TechItem.find(name, TechItem.Kind.SHIP)  # a later reparse links a ship pasted since
        if created or (row.count, row.crew, row.ship) != (values["count"], values["crew"], item):
            row.count, row.crew, row.ship = values["count"], values["crew"], item
            row.save()
            changed = True
    removed, _ = TransferShip.objects.filter(transfer=transfer).exclude(ship_name__in=counts).delete()
    return changed or bool(removed)

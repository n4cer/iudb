"""Offers: members offer resources or ships, others claim parts for one of their planets."""

import pytest
from django.db import IntegrityError, connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import AuditEvent
from core.models import SiteSettings
from fleet.flight_time import Speed, flight_seconds
from fleet.models import FleetSnapshot, ShipStock
from logistics.models import Offer, OfferClaim, OfferLine
from logistics.offer_flights import offer_flights
from mcp.tools import TOOLS, Context
from techtree.models import MemberPlanet, Resource, TechItem

pytestmark = pytest.mark.django_db


@pytest.fixture
def items():
    return {
        "eisen": Resource.for_name("Eisen"),
        "stahl": Resource.for_name("Stahl"),
        "energie": Resource.for_name("Energie"),
        "volk": Resource.for_name("Bevölkerung"),
        "ship": TechItem.objects.create(name="Systrans", slug="systrans", kind=TechItem.Kind.SHIP),
    }


@pytest.fixture
def offer(member, items):
    offer = Offer.objects.create(provider=member, galaxy=3, system=42, position=3, note="Überschuss")
    OfferLine.objects.create(offer=offer, resource=items["eisen"], quantity=1000)
    OfferLine.objects.create(offer=offer, ship=items["ship"], quantity=2)
    return offer


@pytest.fixture
def taker(make_user):
    user = make_user("abnehmer")
    user.home_planet = "3:50:1"
    user.save()
    client = Client()
    client.force_login(user)
    client.user = user
    return client


def lines(offer):
    return {str(line.item): line for line in offer.lines.all()}


def claim(client, offer, target="3:50:1", **quantities):
    data = {"target": target, **{f"line_{lines(offer)[name].pk}": qty for name, qty in quantities.items()}}
    return client.post(reverse("offer_claim", args=[offer.pk]), data)


def test_create_offer(member_client, member, items):
    member.home_planet = "3:42:3"
    member.save()
    form = member_client.get(reverse("offer_create")).content.decode()
    assert 'value="3:42:3"' in form and "Systrans" in form
    assert f'name="res_{items["energie"].pk}"' in form
    assert f'name="res_{items["volk"].pk}"' not in form  # not transportable
    response = member_client.post(
        reverse("offer_create"),
        {
            "origin": "3:42:3",
            "note": "",
            f"res_{items['eisen'].pk}": "5000",
            "ship_row_0": str(items["ship"].pk),
            "ship_qty_0": "1",
        },
    )
    offer = Offer.objects.get()
    assert response.status_code == 302 and response.url == offer.get_absolute_url()
    assert (offer.provider, offer.coords, offer.status) == (member, "3:42:3", Offer.Status.OPEN)
    assert {name: line.quantity for name, line in lines(offer).items()} == {"Eisen": 5000, "Systrans": 1}
    assert AuditEvent.objects.filter(action="offer.created").exists()
    body = member_client.get(reverse("offer_list")).content.decode()
    assert f"#{offer.pk}<" in body and "5.000" in body


def test_create_offer_needs_quantity_and_coords(member_client, items):
    response = member_client.post(reverse("offer_create"), {"origin": "irgendwo"})
    body = response.content.decode()
    assert "Koordinaten wie 3:42:3" in body and "mindestens eine Menge" in body
    assert not Offer.objects.exists()


def test_claim_part_and_rest(taker, offer):
    page = taker.get(offer.get_absolute_url()).content.decode()
    assert "Annehmen" in page and 'value="3:50:1"' in page
    claim(taker, offer, Eisen=400)
    offer.refresh_from_db()
    assert offer.is_open and lines(offer)["Eisen"].remaining == 600
    first = OfferClaim.objects.get()
    assert (first.claimer, first.coords, first.quantity, first.sent_at) == (taker.user, "3:50:1", 400, None)
    claim(taker, offer, target="3:50:2", Eisen=600, Systrans=2)
    offer.refresh_from_db()
    assert offer.status == Offer.Status.DONE and offer.closed_by is None
    assert AuditEvent.objects.filter(action="offer.claimed").count() == 2
    mine = taker.get(reverse("offer_list"), {"status": "all", "mine": "on"}).content.decode()
    assert f"#{offer.pk}<" in mine  # claimed offers count as "mine"


def test_claim_cannot_exceed_and_not_own_offer(member_client, taker, offer):
    claim(taker, offer, Eisen=1001)
    assert not OfferClaim.objects.exists()
    claim(member_client, offer, Eisen=10)
    assert not OfferClaim.objects.exists()
    assert "Annehmen</h4>" not in member_client.get(offer.get_absolute_url()).content.decode()


def test_list_leads_to_the_claim_form(member_client, taker, offer):
    """Members other than the provider get an "annehmen" button; the items link to the offer, not the tech tree."""
    claim_link = f'href="{offer.get_absolute_url()}#annehmen"'
    body = taker.get(reverse("offer_list")).content.decode()
    assert claim_link in body and 'href="/techtree/systrans' not in body
    assert 'id="annehmen"' in taker.get(offer.get_absolute_url()).content.decode()
    assert claim_link not in member_client.get(reverse("offer_list")).content.decode()  # own offer


def test_guest_can_read_but_not_claim(client, guest, offer):
    client.force_login(guest)
    assert client.get(reverse("offer_list")).status_code == 200
    assert "#annehmen" not in client.get(reverse("offer_list")).content.decode()
    assert "Annehmen</h4>" not in client.get(offer.get_absolute_url()).content.decode()
    assert client.get(reverse("offer_create")).status_code == 403
    assert claim(client, offer, Eisen=10).status_code == 403


def test_provider_marks_sent_and_claimer_cannot_withdraw_then(member_client, taker, offer):
    claim(taker, offer, Eisen=100)
    claimed = OfferClaim.objects.get()
    taker.post(reverse("claim_sent", args=[claimed.pk]))
    claimed.refresh_from_db()
    assert claimed.sent_at is None  # only the provider
    member_client.post(reverse("claim_sent", args=[claimed.pk]))
    claimed.refresh_from_db()
    assert claimed.sent_at is not None
    taker.post(reverse("claim_delete", args=[claimed.pk]))
    assert OfferClaim.objects.exists()  # already sent
    member_client.post(reverse("claim_delete", args=[claimed.pk]))
    assert not OfferClaim.objects.exists()


def test_withdrawing_claim_reopens_given_away_offer(taker, offer):
    claim(taker, offer, Eisen=1000, Systrans=2)
    offer.refresh_from_db()
    assert offer.status == Offer.Status.DONE
    last = OfferClaim.objects.last()
    taker.post(reverse("claim_delete", args=[last.pk]))
    offer.refresh_from_db()
    assert offer.is_open


def test_provider_closes_cancels_reopens(member_client, taker, offer):
    member_client.post(reverse("offer_close", args=[offer.pk]))
    offer.refresh_from_db()
    assert offer.status == Offer.Status.DONE and offer.closed_by is not None
    claim(taker, offer, Eisen=10)
    assert not OfferClaim.objects.exists()
    member_client.post(reverse("offer_reopen", args=[offer.pk]))
    member_client.post(reverse("offer_cancel", args=[offer.pk]))
    offer.refresh_from_db()
    assert offer.status == Offer.Status.CANCELLED
    taker.post(reverse("offer_cancel", args=[offer.pk]))
    taker.post(reverse("offer_reopen", args=[offer.pk]))
    offer.refresh_from_db()
    assert offer.status == Offer.Status.CANCELLED  # not the taker's offer


def test_edit_cannot_go_below_claimed(member_client, taker, offer, items):
    claim(taker, offer, Eisen=400)
    data = {
        "origin": "3:42:3",
        "note": "",
        f"res_{items['eisen'].pk}": "300",
        "ship_row_0": str(items["ship"].pk),
        "ship_qty_0": "2",
    }
    response = member_client.post(reverse("offer_edit", args=[offer.pk]), data)
    assert "Nicht weniger als schon vergeben" in response.content.decode()
    data[f"res_{items['eisen'].pk}"] = "400"
    data["ship_qty_0"] = ""
    member_client.post(reverse("offer_edit", args=[offer.pk]), data)
    offer.refresh_from_db()
    assert {name: line.quantity for name, line in lines(offer).items()} == {"Eisen": 400}
    assert offer.status == Offer.Status.DONE  # everything left is claimed


def test_offer_line_needs_resource_or_ship(offer, items):
    with pytest.raises(IntegrityError):
        OfferLine.objects.create(offer=offer, resource=items["eisen"], ship=items["ship"], quantity=1)


def test_only_provider_or_manager_assigns_a_recipient(member_client, member, taker, guest, make_user, offer):
    other = make_user("dritter")

    def assign(client, recipient, quantity=100):
        data = {"recipient": recipient.pk, "target": "3:50:1", f"line_{lines(offer)['Eisen'].pk}": quantity}
        return client.post(reverse("offer_assign", args=[offer.pk]), data)

    assign(taker, other)  # not their offer
    assign(member_client, member)  # not to oneself
    assign(member_client, guest)
    assign(member_client, other, quantity=1001)  # more than offered
    assert not OfferClaim.objects.exists()
    assign(member_client, other)
    assert OfferClaim.objects.get().claimer == other
    assert AuditEvent.objects.filter(action="offer.assigned").count() == 1
    manager = Client()
    manager.force_login(make_user("chefin", "admin"))
    assign(manager, taker.user)
    assert OfferClaim.objects.count() == 2
    page = manager.get(offer.get_absolute_url()).content.decode()
    assert 'id="annehmen"' in page and 'id="zuweisen"' in page
    member_client.post(reverse("offer_cancel", args=[offer.pk]))
    assign(member_client, other)
    assert OfferClaim.objects.count() == 2


# --- flight times to the planets of who looks at it ----------------------------------------------------


@pytest.fixture
def flying(offer, member, items):
    """The provider has one Systrans on the planet of the offer; only the iron is left."""
    items["ship"].attributes = {
        "ship_tables": {
            "Flugdaten": [["Geschwindigkeit Sol", 370], ["Geschwindigkeit Gal", 3900]],
            "Ladekapazität": [["Klasse 1", 600]],
        }
    }
    items["ship"].save()
    snapshot = FleetSnapshot.objects.create(user=member, galaxy=3, system=42, position=3, observed_at=timezone.now())
    ShipStock.objects.create(snapshot=snapshot, name="Systrans", item=items["ship"], count=1)
    offer.lines.filter(ship__isnull=False).delete()
    return offer


def test_flight_times_on_the_pages(flying, taker, member_client, make_user):
    MemberPlanet.objects.create(user=taker.user, name="Kolonie", galaxy=3, system=42, position=5, game_id=5)
    MemberPlanet.objects.create(user=taker.user, name="Fern", galaxy=1, system=2, position=3, game_id=6)
    seconds = flight_seconds((3, 42, 3), (3, 42, 5), Speed(370, 3900))
    near, home, far = offer_flights([flying], taker.user, timezone.now())[flying.pk]
    assert (near.name, near.rounds, round(near.hours * 3600)) == ("Kolonie", 2, seconds)
    assert home.name == "3:50:1" and home.hours > near.hours and far.far and far.hours is None
    page = taker.get(flying.get_absolute_url()).content.decode()
    for text in ("Flugzeit zu deinen Planeten", "2 Std. 21 Min., 2 Flüge für alles", "andere Galaxie, unbekannt"):
        assert text in page, text
    listed = taker.get(reverse("offer_list")).content.decode()
    assert "2 Std. 21 Min. Flug nach Kolonie" in listed and "Fern" not in listed
    assert "Flug nach" not in member_client.get(reverse("offer_list")).content.decode()  # the own offer
    context = Context(user=taker.user, site=SiteSettings.load(), base_url=lambda path: path)
    [row] = TOOLS["offers"].run(context, {})["offers"]
    assert [entry["flight_minutes"] is None for entry in row["flights_to_my_planets"]] == [False, False, True]
    client = Client()
    client.force_login(make_user("gast", "guest"))
    assert "Flug nach" not in client.get(reverse("offer_list")).content.decode()


def test_offered_ships_fly_on_their_own(flying, taker, items):
    flying.lines.all().delete()
    line = OfferLine.objects.create(offer=flying, ship=items["ship"], quantity=1)
    ShipStock.objects.all().delete()
    [flight] = offer_flights([flying], taker.user, timezone.now())[flying.pk]
    assert flight.hours == flight_seconds((3, 42, 3), (3, 50, 1), Speed(370, 3900)) / 3600
    OfferLine.objects.create(offer=flying, resource=items["eisen"], quantity=10)
    offer = Offer.objects.get(pk=line.offer_id)
    assert offer_flights([offer], taker.user, timezone.now())[offer.pk][0].hours is None  # nothing for the iron


def test_the_list_needs_no_more_queries_for_more_offers(flying, taker, items, make_user):
    def queries():
        with CaptureQueriesContext(connection) as found:
            taker.get(reverse("offer_list"))
        return len(found)

    queries()  # fills the caches
    before = queries()
    for number in range(5):
        offer = Offer.objects.create(provider=make_user(f"m{number}"), galaxy=3, system=10, position=number + 1)
        OfferLine.objects.create(offer=offer, resource=items["eisen"], quantity=10)
    assert queries() <= before

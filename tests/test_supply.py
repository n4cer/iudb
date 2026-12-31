"""Resources per planet: what is lacking where, and which own planet can send it."""

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from accounts.models import Absence
from core.models import SiteSettings
from economy.models import PlanetStatus
from fleet.flight_time import Speed, flight_seconds
from fleet.models import FleetSnapshot, Flight, ShipStock
from logistics.models import Offer, OfferClaim, OfferLine, Order, OrderLine
from mcp.tools import TOOLS, Context
from planning.models import BuildPlan
from planning.views import view_plan
from techtree.models import Resource, TechItem

from .test_build_plan import HOME, goal, make_item, make_planet
from .test_forecast import COLONY, outlook_of, stock

pytestmark = pytest.mark.django_db

FAR_AWAY = "3:90:1"


@pytest.fixture
def plan(member):
    return BuildPlan.objects.create(user=member, name="Ausbau", is_active=True)


@pytest.fixture
def yard():
    Resource.for_name("Stahl")
    return make_item("Werft", costs={"Eisen": 1000}, duration="1 Std.")


@pytest.fixture
def planets(member):
    make_planet(member, {})
    make_planet(member, {}, coords=(3, 42, 5), game_id=2, name="Kolonie")


def hours(moment):
    return round((moment - timezone.now()).total_seconds() / 3600, 2)


def transporter(name="Systrans", room=5000, sol=370, **classes):
    tables = {
        "Flugdaten": [["Geschwindigkeit Sol", sol], ["Geschwindigkeit Gal", 3900]],
        "Ladekapazität": [["Klasse 1", room], *([key, value] for key, value in classes.items())],
    }
    return TechItem.objects.create(name=name, kind=TechItem.Kind.SHIP, attributes={"ship_tables": tables})


def park(user, *ships, position=3):
    snapshot = FleetSnapshot.objects.create(
        user=user, galaxy=3, system=42, position=position, observed_at=timezone.now()
    )
    for item, count in ships:
        ShipStock.objects.create(snapshot=snapshot, name=item.name, item=item, count=count)


def fly(user, direction="Hinflug", origin=HOME, position=5, arrives=1.0, cargo=None, ships=()):
    now = timezone.now()
    return Flight.objects.create(
        user=user,
        mission="Transport",
        direction=direction,
        origin=origin,
        galaxy=3,
        system=42,
        position=position,
        arrival_at=now + timedelta(hours=arrives),
        observed_at=now,
        cargo=[{"resource": key, "amount": amount} for key, amount in (cargo or {}).items()],
        ships=[{"name": item.name, "count": count} for item, count in ships],
    )


# one way between the two planets with a Systrans, and with the unloading
FLIGHT = flight_seconds((3, 42, 3), (3, 42, 5), Speed(370, 3900)) / 3600
TRIP = FLIGHT + 5 / 60


def of(plan):
    return outlook_of(plan).supplies


def test_another_planet_sends_what_is_lacking(plan, member, planets, yard):
    stock(member, eisen=(5000, 0))
    stock(member, position=5, eisen=(200, 0))
    goal(plan, yard, 1, COLONY)
    [supply] = of(plan)
    assert (supply.name, supply.steps, supply.missing) == ("Kolonie", ["Werft"], [("Eisen", 800)])
    [transfer] = supply.transfers
    assert (transfer.name, transfer.amounts) == ("Heimat", [("Eisen", 800)])
    assert not supply.rest and not supply.order_url


def test_a_planet_keeps_what_it_needs_itself(plan, member, planets, yard):
    stock(member, eisen=(1300, 0))
    stock(member, position=5, eisen=(700, 0))
    goal(plan, yard, 1, HOME)
    goal(plan, yard, 1, COLONY)
    home, colony = sorted(of(plan), key=lambda supply: supply.place)
    assert not home.missing
    assert colony.missing == [("Eisen", 300)] and colony.transfers[0].amounts == [("Eisen", 300)]


def test_the_rest_is_ordered_for_this_planet(plan, member, planets, yard):
    stock(member, eisen=(300, 0))
    stock(member, position=5, eisen=(200, 0))
    goal(plan, yard, 1, COLONY)
    [supply] = of(plan)
    assert supply.transfers[0].amounts == [("Eisen", 300)] and supply.rest == [("Eisen", 500)]
    query = parse_qs(urlsplit(supply.order_url).query)
    assert query == {"eisen": ["500"], "ziel": [COLONY], "zweck": ["Ausbau"]}


def test_what_is_ordered_or_on_its_way_counts(plan, member, planets, yard):
    stock(member, eisen=(0, 0))
    stock(member, position=5, eisen=(200, 0))
    goal(plan, yard, 1, COLONY)
    fly(member, cargo={"Eisen": 300})
    assert of(plan)[0].missing == [("Eisen", 500)]
    order = Order.objects.create(requester=member, galaxy=3, system=42, position=5)
    OrderLine.objects.create(order=order, resource=Resource.for_name("Eisen"), quantity=700)
    [supply] = of(plan)
    # 300 of the order may be the ones on their way
    assert supply.ordered == [("Eisen", 400)] and supply.rest == [("Eisen", 100)]


def test_production_until_then_is_not_ordered(plan, member, planets, yard):
    stock(member, eisen=(0, 80))
    stock(member, position=5, eisen=(200, 20))
    goal(plan, yard, 1, COLONY)
    [supply] = of(plan)  # together 1000 after eight hours, 360 of them on the colony
    assert supply.missing == [("Eisen", 640)] and not supply.rest
    [transfer] = supply.transfers
    assert transfer.amounts == [("Eisen", 640)] and hours(transfer.ready_at) == 8


def test_a_planet_that_builds_itself_produces_for_others_as_well(plan, member, planets, yard):
    stock(member, eisen=(1600, 40))
    stock(member, position=5, eisen=(200, 0))
    goal(plan, yard, 1, HOME)
    goal(plan, make_item("Stahlwerk", costs={"Eisen": 1500}, duration="3 Std."), 1, COLONY)
    colony = next(supply for supply in of(plan) if supply.place == COLONY)
    # 600 are left at home now, the other 700 are there when the plan starts the building: one flight
    assert colony.missing == [("Eisen", 1300)] and not colony.rest
    [transfer] = colony.transfers
    assert transfer.amounts == [("Eisen", 1300)] and hours(transfer.ready_at) == 17.5


def test_one_flight_is_better_than_two_and_the_nearest_the_best(plan, member, planets, yard):
    make_planet(member, {}, coords=(3, 90, 1), game_id=3, name="Weit weg")
    stock(member, eisen=(100, 0))
    stock(member, position=5, eisen=(0, 0))
    far = stock(member, position=1, eisen=(9000, 0))
    far.system = 90
    far.save()
    goal(plan, yard, 1, COLONY)
    assert [t.place for t in of(plan)[0].transfers] == [FAR_AWAY]
    member.planet_statuses.filter(position=3).update(
        resources={"eisen": {"name": "Eisen", "amount": 2000, "per_hour": 0}}
    )
    assert [t.place for t in of(plan)[0].transfers] == [HOME]


def test_only_the_next_orders_count(plan, member, planets):
    stock(member, eisen=(0, 0))
    stock(member, position=5, eisen=(100, 0))
    goal(plan, make_item("Halle", costs={"Eisen": 100}, duration="30 Std."), 3, COLONY)
    [supply] = of(plan)
    assert supply.steps == ["Halle"] and not supply.missing


def test_a_planet_without_a_known_stock(plan, member, planets, yard):
    goal(plan, yard, 1, COLONY)
    assert of(plan) == []
    stock(member, eisen=(5000, 0))
    [supply] = of(plan)
    assert not supply.known and not supply.missing


def test_the_page(member_client, client, plan, member, planets, yard, make_user):
    stock(member, eisen=(300, 0))
    stock(member, position=5, eisen=(200, 0))
    goal(plan, yard, 1, COLONY)
    page = member_client.get(plan.get_absolute_url()).content.decode()
    for text in ("Rohstoffe je Planet", "Hier fehlen 800 Eisen", "von <strong>Heimat</strong>", "Rest bestellen"):
        assert text in page, text
    BuildPlan.objects.update(is_template=True)
    client.force_login(make_user("anderer"))
    page = client.get(plan.get_absolute_url()).content.decode()
    assert "Hier fehlen" not in page and "Rohstoffe je Planet</h3>" not in page


# --- flight times ------------------------------------------------------------------------------------


def test_the_order_waits_for_the_transport(plan, member, planets, yard):
    stock(member, eisen=(5000, 0))
    stock(member, position=5, eisen=(200, 0))
    park(member, (transporter(), 2))
    goal(plan, yard, 1, COLONY)
    outlook = outlook_of(plan)
    [transfer] = outlook.supplies[0].transfers
    assert transfer.ships == [("Systrans", 1)] and transfer.urgent
    assert round(transfer.hours, 3) == round(FLIGHT, 3) and hours(transfer.arrives_at) == pytest.approx(TRIP, abs=0.02)
    [run] = outlook.forecast.runs
    assert run.start == pytest.approx(TRIP) and run.reason == "wenn der Transport da ist"
    assert not outlook.current
    assert ("wait", "Warten auf Transporte") in [part[:2] for part in outlook.forecast.split()]
    assert outlook.pooled.runs[0].start == 0


def test_with_time_left_it_says_when_to_leave_at_the_latest(plan, member, planets, yard):
    stock(member, eisen=(5000, 0))
    stock(member, position=5, eisen=(200, 0))
    park(member, (transporter(), 1))
    goal(plan, make_item("Halle", costs={"Eisen": 100}, duration="10 Std."), 1, COLONY)
    goal(plan, yard, 1, COLONY)
    outlook = outlook_of(plan)
    [transfer] = outlook.supplies[0].transfers
    assert transfer.ready_at is None and hours(transfer.leave_by) == pytest.approx(10 - TRIP, abs=0.02)
    assert [run.start for run in outlook.forecast.runs] == [0, pytest.approx(10)]


def test_production_has_to_be_carried_as_well(plan, member, planets, yard):
    stock(member, eisen=(0, 100))
    stock(member, position=5, eisen=(0, 0))
    park(member, (transporter(), 1))
    goal(plan, yard, 1, COLONY)
    outlook = outlook_of(plan)
    [transfer] = outlook.supplies[0].transfers
    assert hours(transfer.ready_at) == pytest.approx(10, abs=0.05) and transfer.leave_by == transfer.ready_at
    assert outlook.forecast.runs[0].start == pytest.approx(10 + TRIP, abs=0.05)


def test_too_little_room_takes_several_flights(plan, member, planets, yard):
    stock(member, eisen=(5000, 0))
    stock(member, position=5, eisen=(0, 0))
    park(member, (transporter(room=200), 2))
    goal(plan, yard, 1, COLONY)
    [transfer] = of(plan)[0].transfers
    assert (transfer.ships, transfer.rounds) == ([("Systrans", 2)], 3)
    assert hours(transfer.arrives_at) == pytest.approx(5 * FLIGHT + 3 * 5 / 60, abs=0.02)


def test_a_ship_flies_for_one_planet_at_a_time(plan, member, planets, yard):
    make_planet(member, {}, coords=(3, 42, 1), game_id=3, name="Dritter")
    stock(member, eisen=(5000, 0))
    stock(member, position=5, eisen=(0, 0))
    stock(member, position=1, eisen=(0, 0))
    park(member, (transporter(), 1))
    goal(plan, yard, 1, COLONY)
    goal(plan, yard, 1, "3:42:1")
    starts = sorted(run.start for run in outlook_of(plan).forecast.runs)
    assert starts == [pytest.approx(TRIP), pytest.approx(3 * FLIGHT + 2 * 5 / 60)]


def test_ships_in_the_air_come_back_first(plan, member, planets, yard):
    systrans = transporter()
    stock(member, eisen=(5000, 0))
    stock(member, position=5, eisen=(0, 0))
    flight = fly(member, "Rückflug", origin=COLONY, position=3, arrives=2, ships=[(systrans, 1)])
    goal(plan, yard, 1, COLONY)
    assert outlook_of(plan).forecast.runs[0].start == pytest.approx(2 + TRIP, abs=0.01)
    flight.delete()
    fly(member, position=5, arrives=1, ships=[(systrans, 1)])  # still on its way there, comes back after that
    assert outlook_of(plan).forecast.runs[0].start == pytest.approx(1 + 2 * TRIP, abs=0.01)


def test_cargo_counts_when_it_has_landed(plan, member, planets, yard):
    stock(member, eisen=(0, 0))
    stock(member, position=5, eisen=(200, 0))
    fly(member, cargo={"Eisen": 800}, arrives=3)
    goal(plan, yard, 1, COLONY)
    outlook = outlook_of(plan)
    assert outlook.forecast.runs[0].start == pytest.approx(3 + 5 / 60, abs=0.01)
    assert not outlook.forecast.deliveries
    [supply] = outlook.supplies
    assert not supply.missing and [entry[:2] for entry in supply.coming] == [("Eisen", 800)]


def test_a_planet_with_a_ship_comes_first(plan, member, planets, yard):
    make_planet(member, {}, coords=(3, 42, 9), game_id=3, name="Hafen")
    stock(member, eisen=(5000, 0))
    stock(member, position=9, eisen=(5000, 0))
    stock(member, position=5, eisen=(0, 0))
    park(member, (transporter(), 1), position=9)
    goal(plan, yard, 1, COLONY)
    assert [t.name for t in of(plan)[0].transfers] == ["Hafen"]


def test_without_a_known_ship_the_dates_stay(plan, member, planets, yard):
    stock(member, eisen=(5000, 0))
    stock(member, position=5, eisen=(0, 0))
    park(member, (transporter("Lurch", room=0, **{"Klasse 2": 2000}), 1))  # cannot load iron
    goal(plan, yard, 1, COLONY)
    outlook = outlook_of(plan)
    assert outlook.supplies[0].transfers[0].hours is None and outlook.forecast.runs[0].start == 0


def test_the_page_names_ships_and_times(member_client, plan, member, planets, yard):
    stock(member, eisen=(5000, 0))
    stock(member, position=5, eisen=(200, 0))
    park(member, (transporter(), 2))
    goal(plan, yard, 1, COLONY)
    page = member_client.get(plan.get_absolute_url()).content.decode()
    for text in ("jetzt losschicken", "Flug 2 Std.", "mit 1 × Systrans", "wenn der Transport da ist"):
        assert text in page, text


# --- offers and stocks of other members --------------------------------------------------------------


@pytest.fixture
def other(make_user):
    user = make_user("nova")
    make_planet(user, {}, coords=(3, 42, 7), game_id=70, name="Novaheim")
    return user


def seen_by(plan, viewer=None):
    """The planets as the plan page shows them."""
    return view_plan(plan, viewer or plan.user, timezone.now()).outlook.supplies


@pytest.fixture
def short(plan, member, planets, yard):
    """The colony lacks 1000 iron, and the member has none."""
    stock(member, eisen=(0, 0))
    stock(member, position=5, eisen=(0, 0))
    goal(plan, yard, 1, COLONY)


def test_a_member_with_stock_could_help(plan, short, other):
    stock(other, position=7, eisen=(4000, 0))
    park(other, (transporter(), 1), position=7)
    [supply] = seen_by(plan)
    [helper] = supply.helpers
    assert (helper.user, helper.name, helper.amounts) == (other, "Novaheim", [("Eisen", 1000)])
    assert round(helper.hours, 3) == round(FLIGHT, 3)
    assert supply.rest == [("Eisen", 1000)] and supply.order_url  # still to be ordered


def test_they_keep_what_their_own_plan_needs_next(plan, short, other):
    stock(other, position=7, eisen=(1400, 0))
    theirs = BuildPlan.objects.create(user=other, name="Geheim", is_active=True)
    goal(theirs, make_item("Bunker", costs={"Eisen": 1000}, duration="1 Std."), 1, "3:42:7")
    assert seen_by(plan)[0].helpers[0].amounts == [("Eisen", 400)]


def test_who_is_not_asked(plan, short, other, make_user, guest):
    status = stock(other, position=7, eisen=(4000, 0))
    absence = Absence.objects.create(user=other, start=timezone.localdate(), end=timezone.localdate())
    stock(guest, position=8, eisen=(4000, 0))
    assert not seen_by(plan)[0].helpers  # absent, and a guest
    absence.delete()
    assert seen_by(plan)[0].helpers
    PlanetStatus.objects.filter(pk=status.pk).update(seen_at=timezone.now() - timedelta(days=4))
    assert not seen_by(plan)[0].helpers  # nobody knows what is there now


def test_offers_come_first_and_count_once_claimed(plan, short, other, member):
    stock(other, position=7, eisen=(1200, 0))
    offer = Offer.objects.create(provider=other, galaxy=3, system=42, position=7)
    line = OfferLine.objects.create(offer=offer, resource=Resource.for_name("Eisen"), quantity=700)
    [supply] = seen_by(plan)
    assert [(hint.offer, hint.amounts) for hint in supply.offers] == [(offer, [("Eisen", 700)])]
    assert supply.helpers[0].amounts == [("Eisen", 300)]  # of the 500 that are not offered
    OfferClaim.objects.create(line=line, claimer=member, galaxy=3, system=42, position=5, quantity=700)
    [supply] = seen_by(plan)
    assert supply.ordered == [("Eisen", 700)] and supply.rest == [("Eisen", 300)] and not supply.offers
    assert supply.helpers[0].amounts == [("Eisen", 300)]


def test_an_offer_tells_the_flight_time(member_client, plan, short, other, make_user):
    Resource.for_name("Eisen")

    def offer(provider, amount, *coords):
        found = Offer.objects.create(provider=provider, galaxy=coords[0], system=coords[1], position=coords[2])
        OfferLine.objects.create(offer=found, resource=Resource.for_name("Eisen"), quantity=amount)
        return found

    albi = make_user("albi")
    far, unknown, near = offer(albi, 300, 2, 10, 1), offer(albi, 300, 3, 40, 2), offer(other, 300, 3, 42, 7)
    park(other, (transporter(), 1), position=7)
    Absence.objects.create(user=other, start=timezone.localdate(), end=timezone.localdate())  # offered all the same
    hints = seen_by(plan)[0].offers
    assert [(hint.offer, hint.far) for hint in hints] == [(near, False), (unknown, False), (far, True)]
    assert round(hints[0].hours, 3) == round(FLIGHT, 3) and hints[1].hours is None and hints[2].hours is None
    page = member_client.get(plan.get_absolute_url()).content.decode()
    for text in ("ab 3:42:7, Flug 2 Std.", "ab 3:40:2, Flugzeit unbekannt", "ab 2:10:1, andere Galaxie, Flugzeit"):
        assert text in page, text


def test_nobody_is_loaded_if_nothing_is_lacking(plan, member, planets, yard, other, monkeypatch):
    stock(member, position=5, eisen=(5000, 0))
    stock(other, position=7, eisen=(4000, 0))
    goal(plan, yard, 1, COLONY)
    monkeypatch.setattr("planning.helpers.member_states", lambda *a: pytest.fail("not needed"))
    assert not seen_by(plan)[0].helpers


def test_the_page_names_helpers_but_not_their_plans(member_client, plan, short, other, make_user, client):
    stock(other, position=7, eisen=(1400, 0))
    theirs = BuildPlan.objects.create(user=other, name="Geheim", is_active=True)
    goal(theirs, make_item("Bunker", costs={"Eisen": 1000}, duration="1 Std."), 1, "3:42:7")
    offer = Offer.objects.create(provider=make_user("albi"), galaxy=3, system=42, position=9)
    OfferLine.objects.create(offer=offer, resource=Resource.for_name("Eisen"), quantity=100)
    page = member_client.get(plan.get_absolute_url()).content.decode()
    for text in ("Angebot von albi", "Könnten aushelfen", "<strong>nova</strong>: 400 Eisen von Novaheim"):
        assert text in page, text
    assert "Bunker" not in page.split("Rohstoffe je Planet</h3>")[1].split("</section>")[0] and "Geheim" not in page


def test_many_members_need_no_more_queries(plan, short, make_user, django_assert_max_num_queries):
    def add(number):
        user = make_user(f"m{number}")
        make_planet(user, {}, coords=(3, 50, number), game_id=100 + number, name=f"P{number}")
        status = stock(user, position=number, eisen=(300, 0))
        PlanetStatus.objects.filter(pk=status.pk).update(system=50)

    add(1)
    with CaptureQueriesContext(connection) as few:
        seen_by(plan)
    for number in range(2, 9):
        add(number)
    with django_assert_max_num_queries(len(few)):
        assert len(seen_by(plan)[0].helpers) == 3


def test_the_mcp_tool_names_them_too(plan, short, other, member):
    stock(other, position=7, eisen=(4000, 0))
    context = Context(user=member, site=SiteSettings.load(), base_url=lambda path: f"https://iudb.test{path}")
    [supply] = TOOLS["build_plans"].run(context, {"id": plan.pk})["supply"]
    [helper] = supply["members_with_stock"]
    assert (helper["member"], helper["coords"], helper["amounts"]) == ("nova", "3:42:7", {"Eisen": 1000})
    assert supply["open_offers"] == [] and supply["to_order"] == {"Eisen": 1000}

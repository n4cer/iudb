"""Resources per planet: what is lacking where, and which own planet can send it."""

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from django.utils import timezone

from fleet.models import Flight
from logistics.models import Order, OrderLine
from planning.models import BuildPlan
from planning.supply import supplies
from techtree.models import Resource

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


def of(plan):
    return supplies(outlook_of(plan), plan.name)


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
    now = timezone.now()
    Flight.objects.create(
        user=member,
        mission="Transport",
        direction="Hinflug",
        origin=HOME,
        galaxy=3,
        system=42,
        position=5,
        arrival_at=now + timedelta(hours=1),
        observed_at=now,
        cargo=[{"resource": "Eisen", "amount": 300}],
    )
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
    assert supply.missing == [("Eisen", 640)] and not supply.transfers
    assert supply.produced == [("Eisen", 640)] and not supply.rest


def test_a_planet_that_builds_itself_produces_for_others_as_well(plan, member, planets, yard):
    stock(member, eisen=(1600, 40))
    stock(member, position=5, eisen=(200, 0))
    goal(plan, yard, 1, HOME)
    goal(plan, make_item("Stahlwerk", costs={"Eisen": 1500}, duration="3 Std."), 1, COLONY)
    colony = next(supply for supply in of(plan) if supply.place == COLONY)
    # 600 are left at home now, the other 700 are there when the plan starts the building
    assert colony.missing == [("Eisen", 1300)] and colony.transfers[0].amounts == [("Eisen", 600)]
    assert colony.produced == [("Eisen", 700)] and not colony.rest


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

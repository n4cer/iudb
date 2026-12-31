"""The forecast of a plan: what starts when, what it waits for, and what would make it faster."""

from datetime import datetime, timedelta
from math import inf

import pytest
from django.utils import timezone

from economy.models import PlanetStatus
from fleet.models import Yard, YardSnapshot
from ingest.models import Paste
from planning.advice import advice
from planning.catalog import Catalog
from planning.evaluate import Part, Step, progress
from planning.forecast import Account, Block, Forecast, Lane, Pace, Run
from planning.holdings import MAX_AGE_HOURS, Holdings, member_state
from planning.models import BuildPlan, PlanGoal
from planning.outlook import look
from planning.timeline import timeline
from techtree.models import Resource

from .test_build_plan import HOME, build, goal, make_item, make_planet

pytestmark = pytest.mark.django_db

COLONY = "3:42:5"


@pytest.fixture
def plan(member):
    return BuildPlan.objects.create(user=member, name="Werft", is_active=True)


@pytest.fixture
def mine():
    return make_item("Mine", costs={"Eisen": 100}, duration="3 Std.")


@pytest.fixture
def robotics():
    return make_item("Robotik", "research", fp=100)


def stock(user, rate=None, position=3, seen=None, storage=None, people=None, **resources):
    """Newest snapshot of a planet; ``eisen=(40, 10)``: 40 there, 10 more per hour."""
    values = {
        key: {"name": key.capitalize(), "amount": amount, "per_hour": per_hour}
        for key, (amount, per_hour) in resources.items()
    }
    for key, room in (storage or {}).items():
        values.setdefault(key, {"name": key.capitalize(), "amount": 0, "per_hour": 0})["storage"] = room
    return PlanetStatus.objects.create(
        user=user,
        galaxy=3,
        system=42,
        position=position,
        resources=values,
        fp_per_hour=rate,
        population_free=people,
        seen_at=seen or timezone.now(),
        is_latest=True,
        paste=Paste.objects.create(submitted_by=user, raw_text=f"{user} {position}"),
    )


def outlook_of(plan):
    now = timezone.now()
    member = None if plan.from_scratch else member_state(plan.user, now)
    return look(plan, list(plan.goals.select_related("item")), member, Catalog(), now)


def forecast_of(plan):
    return outlook_of(plan).forecast


def runs(forecast):
    """(title, where, start, end) of every step, soonest first."""
    return [(run.step.title, run.lane.label, round(run.start, 2), round(run.end, 2)) for run in forecast.runs]


# --- stock and research over time -------------------------------------------------------------------


def test_the_stock_grows_until_there_is_enough():
    account = Account(100, 10)
    assert account.earliest(100, 0) == 0
    assert account.earliest(150, 0) == 5
    assert account.earliest(150, 8) == 8
    account.speed_up(40, 1)  # 110 after an hour, then 50 per hour
    assert account.earliest(160, 0) == 2
    assert Account(100, 0).earliest(150, 0) == inf
    assert Account(100, -10).earliest(100, 5) == 5  # what runs dry is a hint, not a reason to wait


def test_what_is_reserved_for_later_is_not_spent_before():
    account = Account(200, 10)
    account.change(-150, 5)  # leaves 100 after five hours
    assert account.earliest(100, 0) == 0
    assert account.earliest(120, 0) == 7
    account.change(-100, 0)
    assert account.earliest(10, 0) == 6  # nothing is left at five hours


def test_shortage():
    account = Account(30, 0)
    assert account.shortage(100, 0) == 70
    account.change(-20, 4)
    assert account.shortage(30, 0) == 20
    assert account.shortage(5, 0) == 0


def test_research_gets_faster_while_it_runs():
    pace = Pace(50)
    assert pace.end(0, 100) == 2
    pace.speed_up(50, 1)
    assert pace.end(0, 100) == 1.5
    assert pace.end(1, 100) == 2
    assert Pace(0).end(0, 10) == inf


def test_a_lane_uses_the_first_gap_that_is_long_enough():
    lane = Lane("build")
    lane.take(None, 0, 2)
    lane.take(None, 5, 9)
    assert lane.fit(0, lambda start: 3) == (2, True, None)
    assert lane.fit(0, lambda start: 4) == (9, True, None)
    assert lane.fit(3, lambda start: 1) == (3, False, None)


# --- schedule ---------------------------------------------------------------------------------------


def test_a_building_waits_for_its_resources(plan, member, mine):
    make_planet(member, {})
    stock(member, eisen=(40, 10))
    goal(plan, mine, 2, HOME)
    forecast = forecast_of(plan)
    # 60 are missing for the first one, after it the stock is empty
    assert runs(forecast) == [("2 × Mine", "Heimat", 6, 19)]
    (run,) = forecast.runs
    assert [(round(block.start), round(block.end)) for block in run.blocks] == [(6, 9), (16, 19)]
    assert run.reason == "wenn genug Eisen da ist"
    assert run.first_costs == [("Eisen", 100)]
    # 200 iron take 16 hours, no matter what is built meanwhile; only the last mine comes on top
    assert [(css, label, round(hours)) for css, label, hours in forecast.split()] == [
        ("wait", "Warten auf Eisen", 16),
        ("build", "Bauen", 3),
    ]
    assert not forecast.current and [run.step.title for run in forecast.coming] == ["2 × Mine"]


def test_what_a_building_brings_counts_from_its_end_on(plan, member, mine):
    mine.effects = ["+20 Eisen"]
    mine.save()
    make_planet(member, {})
    stock(member, eisen=(40, 10))
    goal(plan, mine, 2, HOME)
    (run,) = forecast_of(plan).runs
    # 30 are there after nine hours, the first mine makes it 30 per hour
    assert [round(block.start, 2) for block in run.blocks] == [6, 11.33]


def test_planets_build_at_the_same_time_and_research_comes_one_by_one(plan, member, mine, robotics):
    alloys = make_item("Legierungen", "research", fp=300)
    make_planet(member, {})
    make_planet(member, {}, coords=(3, 42, 5), game_id=2, name="Kolonie")
    stock(member, rate=100, eisen=(1000, 0))
    goal(plan, mine, 1, HOME)
    goal(plan, mine, 1, COLONY)
    goal(plan, robotics)
    goal(plan, alloys)
    assert runs(forecast_of(plan)) == [
        ("Robotik", "Forschung", 0, 1),
        ("Mine", "Heimat", 0, 3),
        ("Mine", "Kolonie", 0, 3),
        ("Legierungen", "Forschung", 1, 4),
    ]


def test_requirements_have_to_be_finished_first(plan, member, robotics):
    yard = make_item("Werft", requires=[robotics], duration="2 Std.", attributes={"free": True})
    make_planet(member, {})
    stock(member, rate=50)
    goal(plan, yard, 1, HOME)
    forecast = forecast_of(plan)
    assert runs(forecast) == [("Robotik", "Forschung", 0, 2), ("Werft", "Heimat", 2, 4)]
    assert forecast.runs[1].reason == "nach der Forschung Robotik"
    assert [run.step.title for run in forecast.current] == ["Robotik"]


def test_a_later_goal_never_takes_what_an_earlier_one_waits_for(plan, member, mine):
    yard = make_item("Werft", costs={"Eisen": 200}, duration="1 Std.")
    tower = make_item("Turm", costs={"Wasser": 5}, duration="1 Std.")
    make_planet(member, {})
    make_planet(member, {}, coords=(3, 42, 5), game_id=2, name="Kolonie")
    stock(member, eisen=(100, 10), wasser=(50, 0))
    goal(plan, yard, 1, HOME)
    goal(plan, mine, 1, COLONY)
    goal(plan, tower, 1, COLONY)
    assert runs(forecast_of(plan)) == [
        ("Turm", "Kolonie", 0, 1),  # needs no iron, so it may start earlier
        ("Werft", "Heimat", 10, 11),
        ("Mine", "Kolonie", 20, 23),
    ]


def test_what_nobody_produces_counts_as_delivered(plan, member):
    tower = make_item("Turm", costs={"Stahl": 80, "Eisen": 10}, duration="1 Std.")
    make_planet(member, {})
    stock(member, eisen=(10, 0), stahl=(30, 0))
    goal(plan, tower, 1, HOME)
    forecast = forecast_of(plan)
    assert runs(forecast) == [("Turm", "Heimat", 0, 1)]
    assert forecast.delivered == [("Stahl", 50)]


def test_running_orders_come_first_and_a_free_slot_can_be_filled(plan, member, mine):
    planet = make_planet(member, {})  # two build slots
    build(planet, mine, hours=2)
    stock(member, eisen=(500, 0))
    goal(plan, mine, 3, HOME)
    forecast = forecast_of(plan)
    (run,) = forecast.runs
    assert (round(run.start), round(run.end), run.reason) == (2, 8, "nach dem laufenden Auftrag")
    assert run.queue_now and forecast.current == [run]
    planet.slots = 1
    planet.save()
    assert not forecast_of(plan).current


def test_yards_build_as_many_ships_at_a_time_as_they_have_slots(plan, member):
    scout = make_item("Scout", "ship", duration="1 Std.", costs={"Eisen": 1})
    planet = make_planet(member, {})
    yards = YardSnapshot.objects.create(user=member, observed_at=timezone.now())
    for name, slots in (("klein", 2), ("groß", 1)):
        Yard.objects.create(snapshot=yards, planet_game_id=planet.game_id, yard_type=name, slots=slots)
    stock(member, eisen=(500, 0))
    goal(plan, scout, 10, HOME)
    assert runs(forecast_of(plan)) == [("10 × Scout", "Heimat", 0, 4)]
    plan.goals.update(amount=120)
    assert runs(forecast_of(plan)) == [("120 × Scout", "Heimat", 0, 40)]


def test_no_date_without_research_points(plan, member, mine, robotics):
    make_planet(member, {})
    goal(plan, robotics)
    goal(plan, mine, 1, HOME)
    outlook = outlook_of(plan)
    assert outlook.forecast.finish_of(0) is None and outlook.forecast.finish_of(1) is not None
    assert outlook.finish is None and not outlook.forecast.complete
    assert not outlook.forecast.with_stock


def test_a_new_start_has_no_dates(plan, member, mine):
    plan.from_scratch = True
    goal(plan, mine)
    outlook = outlook_of(plan)
    assert outlook.forecast is None and outlook.finish is None
    assert outlook.current == outlook.coming == outlook.brakes == []
    assert timeline(outlook.forecast) is None


def test_when_a_goal_outside_the_plan_is_reached(plan, member, mine):
    """Team goals ask the active plan of a member that way."""
    planet = make_planet(member, {mine: 1})
    build(planet, mine, hours=2)
    stock(member, eisen=(500, 0))
    goal(plan, mine, 4, HOME)
    outlook = outlook_of(plan)
    have = outlook.result.member.have

    def hours(amount):
        return round(outlook.forecast.when(progress(have, PlanGoal(item=mine, amount=amount)))[0], 1)

    assert [hours(amount) for amount in (1, 2, 3, 4, 5)] == [0, 2, 5, 8, inf]


def test_hints_name_what_the_schedule_leaves_out(plan, member):
    smelter = make_item(
        "Hütte", costs={"Eisen": 5000}, effects=["−30 Eisen/h"], attributes={"workers": 40}, duration="1 Std."
    )
    make_planet(member, {})
    stock(member, eisen=(9000, 10), storage={"eisen": 4000}, people=15)
    goal(plan, smelter, 1, HOME)
    hints = [hint.text for hint in forecast_of(plan).hints]
    assert hints == [
        "Eisen: Danach verbrauchst du 20 pro Stunde mehr, als du herstellst.",
        "Hütte kostet 5.000 Eisen, in dein Lager passen 4.000. Bau vorher das Lager aus.",
        "Es fehlen 25 freie Einwohner. Plane Wohnhäuser ein.",
    ]


def test_what_takes_the_longest(plan, member, mine, robotics):
    make_planet(member, {})
    stock(member, rate=5, eisen=(0, 20))
    goal(plan, robotics)
    goal(plan, make_item("Werft", requires=[robotics], costs={"Eisen": 500}, duration="1 Std."), 1, HOME)
    brakes = [(label, round(hours)) for _, label, hours in outlook_of(plan).brakes]
    assert brakes == [("Forschen", 20), ("Warten auf Eisen", 5)]


# --- stock of a page that is some hours old ---------------------------------------------------------


def test_the_stock_is_worked_out_for_now(member):
    ago = timezone.now() - timedelta(hours=5)
    stock(member, seen=ago, storage={"wasser": 120}, eisen=(100, 10), wasser=(100, 10), chemie=(100, -30))
    amounts = member_state(member, timezone.now()).stock.amounts
    assert amounts == {"eisen": 150, "wasser": 120, "chemie": 0}


def test_an_old_page_is_not_carried_on_for_ever(member):
    stock(member, seen=timezone.now() - timedelta(days=30), eisen=(100, 10))
    assert member_state(member, timezone.now()).stock.amounts["eisen"] == 100 + 10 * MAX_AGE_HOURS


# --- suggestions ------------------------------------------------------------------------------------


def suggestions(plan):
    now, goals = timezone.now(), list(plan.goals.select_related("item"))
    catalog = Catalog()
    outlook = look(plan, goals, member_state(plan.user, now), catalog, now)
    return {entry.kind: entry for entry in advice(outlook, goals, catalog, now)}


def test_more_production_is_suggested_when_the_plan_waits(plan, member, mine):
    mine.effects = ["+20 Eisen"]
    mine.save()
    make_planet(member, {})
    stock(member, eisen=(100, 10))
    yard = make_item("Werft", costs={"Eisen": 3000}, duration="1 Std.")
    goal(plan, yard, 1, HOME)
    found = suggestions(plan)
    assert found["add"].text.startswith("Bau zuerst") and "Mine auf Heimat" in found["add"].text
    assert (found["add"].goal.item, found["add"].goal.planet) == (mine, HOME)
    assert found["order"].text == "Bestell das Fehlende bei der Allianz"
    assert found["order"].saves > found["add"].saves > 100
    # the suggestion can be taken over: put it first, and the plan is done that much sooner
    before = forecast_of(plan).end
    plan.add(mine, found["add"].goal.amount, HOME, first=True)
    assert before - forecast_of(plan).end == pytest.approx(found["add"].saves, abs=0.1)


def test_a_goal_that_speeds_up_the_rest_belongs_in_front(plan, member, mine):
    mine.effects = ["+50 Eisen"]
    mine.save()
    make_planet(member, {})
    stock(member, eisen=(100, 10))
    goal(plan, make_item("Werft", costs={"Eisen": 3000}, duration="1 Std."), 1, HOME)
    late = goal(plan, mine, 1, HOME)
    move = suggestions(plan)["move"]
    assert move.goal == late and move.text == "Zieh „Mine“ ganz nach vorn" and move.saves > 100


def test_no_suggestion_without_a_date_or_a_gain(plan, member, mine, robotics):
    make_planet(member, {})
    assert suggestions(plan) == {}
    goal(plan, mine, 1, HOME)
    stock(member, eisen=(500, 10))
    assert suggestions(plan) == {}  # nothing brakes it
    goal(plan, robotics)  # nobody knows how long that takes
    assert suggestions(plan) == {}


# --- picture ----------------------------------------------------------------------------------------


def test_timeline_of_a_plan(plan, member, mine):
    planet = make_planet(member, {})
    build(planet, make_item("Lager"), hours=2)
    stock(member, eisen=(100, 10))
    goal(plan, mine, 2, HOME)
    picture = timeline(forecast_of(plan))
    (row,) = picture.rows
    assert (row.icon, row.label) == ("building", "Heimat")
    assert [(bar.css, bar.title) for bar in row.bars] == [
        ("busy", "Lager"),
        ("kind-building", "2 × Mine"),
        ("kind-building", "2 × Mine"),
    ]
    assert all(0 <= bar.left and bar.left + bar.width <= 100 for bar in row.bars)
    assert [(mark.label, mark.title) for mark in picture.marks] == [("1", "Ziel erreicht")]
    assert not picture.has_ships


def test_goals_reached_at_the_same_time_share_a_mark():
    now = datetime(2026, 12, 30, 10, 20, tzinfo=timezone.get_current_timezone())
    states = [progress(Holdings(), PlanGoal(item=make_item(f"Haus {number}"))) for number in range(1, 7)]
    lane, step = Lane("build", HOME, "Heimat"), Step(states[0].goal.item)
    lane.runs.append(Run(lane, states[0], step, [Block(states[0], step, Part(1, {}, 1), start=0, end=100)], now, {}))
    picture = timeline(Forecast(now, states, lanes=[lane], ends=[1, 100, 100, 101, 50, inf]))
    assert [(mark.label, mark.title) for mark in picture.marks] == [
        ("1", "Ziel erreicht"),
        ("5", "Ziel erreicht"),
        ("2, 3, 4", "3 Ziele erreicht"),
    ]
    assert [label for _, label in picture.ticks] == ["Do 31.12.", "Fr 01.01.", "Sa 02.01.", "So 03.01."]


# --- steel works ------------------------------------------------------------------------------------


@pytest.fixture
def works():
    Resource.for_name("Energie")
    return make_item("Stahlwerk", costs={"Eisen": 100}, duration="1 Std.", effects=["stahl kapazitaet: 20"])


@pytest.fixture
def frame():
    return make_item("Gerüst", costs={"Stahl": 200}, duration="1 Std.")


def test_what_can_be_spared_for_good():
    account = Account(100, 10)
    assert account.spare(0) == 10
    account.change(-150, 10)  # 50 left after ten hours
    assert account.spare(0) == 5
    assert account.spare(10) == 10
    account.speed_up(-8, 20)
    assert account.spare(10) == 2
    assert Account(100, -5).spare(0) == 0


def test_a_new_steel_works_brings_steel_from_iron(plan, member, works, frame):
    make_planet(member, {})
    stock(member, eisen=(100, 100), stahl=(0, 5), energie=(0, 50))
    goal(plan, works, 1, HOME)
    goal(plan, frame, 1, HOME)
    forecast = forecast_of(plan)
    # 5 steel in the first hour, then 25 per hour, instead of 40 hours
    assert runs(forecast)[-1] == ("Gerüst", "Heimat", 8.8, 9.8)
    assert any("+20 Stahl pro Stunde" in hint.text and "−40 Eisen" in hint.text for hint in forecast.hints)


def test_a_steel_works_runs_only_as_far_as_the_production_goes(plan, member, works, frame):
    make_planet(member, {})
    stock(member, eisen=(5000, 20), stahl=(0, 5), energie=(0, 50))
    goal(plan, works, 1, HOME)
    goal(plan, frame, 1, HOME)
    forecast = forecast_of(plan)
    assert round(forecast.runs[-1].start, 2) == 14  # half the load: 15 steel per hour
    assert any("+10 Stahl" in hint.text for hint in forecast.hints)


def test_steel_works_stand_still_when_the_iron_is_needed(plan, member, works):
    make_planet(member, {})
    stock(member, eisen=(100, 50), stahl=(0, 5), energie=(0, 50))
    goal(plan, works, 1, HOME)
    goal(plan, make_item("Halle", costs={"Eisen": 1000}, duration="1 Std."), 1, HOME)
    forecast = forecast_of(plan)
    assert runs(forecast)[-1][2] == 20 and not forecast.hints


def test_a_steel_works_takes_nothing_from_an_earlier_goal(plan, member, works, frame):
    make_planet(member, {})
    make_planet(member, {}, coords=(3, 42, 5), game_id=2, name="Kolonie")
    stock(member, eisen=(100, 50), stahl=(0, 5), energie=(0, 50))
    hall = goal(plan, make_item("Halle", costs={"Eisen": 1000}, duration="1 Std."), 1, HOME)
    goal(plan, works, 1, COLONY)
    goal(plan, frame, 1, COLONY)
    forecast = forecast_of(plan)
    assert hall.item.name == forecast.goals[0].goal.item.name
    assert forecast.goals[0].steps and round(forecast.ends[0], 2) == 19  # as without the steel works


def test_steel_works_are_suggested_when_steel_is_missing(plan, member, works):
    make_planet(member, {})
    stock(member, eisen=(5000, 500), stahl=(0, 5), energie=(0, 500))
    goals = [goal(plan, make_item("Gerüst", costs={"Stahl": 2000}, duration="1 Std."), 1, HOME)]
    outlook = outlook_of(plan)
    found = advice(outlook, goals, Catalog(), timezone.now())
    assert any(entry.kind == "add" and "Stahlwerk" in entry.text for entry in found)


def test_each_conversion_is_decided_on_its_own(plan, member, works, frame):
    """The steel works help, while the rolling mill would take the steel the last goal waits for."""
    make_planet(member, {})
    stock(member, eisen=(1000, 100), stahl=(0, 5), energie=(0, 50), vv4a=(0, 0))
    mill = make_item("Walzwerk", costs={"Eisen": 10}, duration="1 Std.", effects=["vv4a kapazitaet: 20"])
    Resource.for_name("VV4A")
    goal(plan, works, 1, HOME)
    goal(plan, mill, 1, HOME)
    goal(plan, frame, 1, HOME)
    [hint] = [hint.text for hint in forecast_of(plan).hints if "Umwandlung" in hint.text]
    assert "+20 Stahl" in hint and "VV4A" not in hint


def test_a_rolling_mill_makes_vv4a_from_steel(plan, member):
    make_planet(member, {})
    stock(member, stahl=(0, 40), vv4a=(0, 1))
    mill = make_item("Walzwerk", duration="1 Std.", effects=["vv4a kapazitaet: 20"])
    goal(plan, mill, 1, HOME)
    goal(plan, make_item("Panzer", costs={"VV4A": 211, "Stahl": 1}, duration="1 Std."), 1, HOME)
    # one per hour, 21 as soon as the mill is there
    assert round(forecast_of(plan).runs[-1].start, 2) == 11


# --- making what would have to be delivered -----------------------------------------------------------


@pytest.fixture
def mill():
    Resource.for_name("VV4A")
    return make_item("Walzwerk", costs={"Stahl": 50}, duration="2 Std.", effects=["vv4a kapazitaet: 20"])


def test_a_rolling_mill_is_suggested_instead_of_deliveries(plan, member, mill):
    make_planet(member, {})
    stock(member, stahl=(100, 200), vv4a=(0, 0))
    goal(plan, make_item("Basis", costs={"VV4A": 2000}, duration="50 Std."), 1, HOME)
    before = forecast_of(plan)
    assert before.deliveries == {"vv4a": 2000}
    tip = suggestions(plan)["make"]
    assert tip.text.startswith("Stell VV4A selbst her: Bau zuerst") and "Walzwerk auf Heimat" in tip.text
    assert "die 2.000 VV4A nicht liefern lassen" in tip.note and tip.saves < 0
    # taken over, the plan counts on the mill and no longer on others
    plan.add(mill, tip.goal.amount, tip.goal.planet, first=True)
    after = forecast_of(plan)
    assert not after.deliveries and before.end - after.end == pytest.approx(tip.saves, abs=0.1)
    assert any("VV4A pro Stunde" in hint.text for hint in after.hints)
    assert "make" not in suggestions(plan)


def test_a_mill_that_needs_research_first_is_suggested_with_it(plan, member, robotics):
    Resource.for_name("VV4A")
    Resource.for_name("Stahl")
    make_item("Walzwerk", requires=[robotics], duration="2 Std.", effects=["vv4a kapazitaet: 20"])
    make_planet(member, {})
    stock(member, rate=50, stahl=(100, 200), vv4a=(0, 0))
    goal(plan, make_item("Basis", costs={"VV4A": 2000}, duration="50 Std."), 1, HOME)
    assert "Walzwerk" in suggestions(plan)["make"].text


def test_no_mill_without_enough_steel(plan, member, mill):
    make_planet(member, {})
    stock(member, stahl=(100, 2), vv4a=(0, 0))
    goal(plan, make_item("Basis", costs={"VV4A": 20000}, duration="50 Std."), 1, HOME)
    assert "make" not in suggestions(plan)  # one per hour would take more than two years
    plan.add(mill, 1, HOME, first=True)
    assert forecast_of(plan).deliveries == {"vv4a": 20000}


def test_the_plan_page_offers_to_make_it(member_client, plan, member, mill):
    make_planet(member, {})
    stock(member, stahl=(100, 200), vv4a=(0, 0))
    goal(plan, make_item("Basis", costs={"VV4A": 2000}, duration="50 Std."), 1, HOME)
    page = member_client.get(plan.get_absolute_url()).content.decode()
    assert "Stell VV4A selbst her" in page and "nicht liefern lassen" in page and "in den Plan" in page

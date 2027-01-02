"""Build plans: goals, prerequisites, progress and what is missing."""

import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from economy.models import PlanetStatus
from fleet.models import FleetSnapshot, ShipStock
from ingest.models import Paste
from planning.evaluate import evaluate
from planning.models import BuildPlan, PlanGoal
from techtree.models import (
    Construction,
    Cost,
    CostFactor,
    MemberPlanet,
    OwnedTech,
    PlanetBuilding,
    Requirement,
    Resource,
    TechItem,
)

pytestmark = pytest.mark.django_db

HOME = "3:42:3"


def make_item(name, kind="building", requires=(), costs=None, **fields):
    item = TechItem.objects.create(name=name, slug=name.lower().replace(" ", "-"), kind=kind, **fields)
    for required in requires:
        Requirement.objects.create(item=item, requires=required, origin=item)
    for resource, amount in (costs or {}).items():
        Cost.objects.create(item=item, resource=Resource.for_name(resource), amount=amount)
    return item


@pytest.fixture
def tree():
    robotics = make_item("Robotik", "research", fp=100)
    alloys = make_item("Legierungen", "research", [robotics], fp=300)
    mine = make_item("Mine", costs={"Eisen": 100, "Stahl": 50}, duration="3 Std.", attributes={"workers": 10})
    steel = make_item("Stahlwerk", requires=[mine], costs={"Eisen": 150}, duration="1 Std.")
    yard = make_item("Werft", requires=[alloys, steel], costs={"Eisen": 1000}, duration="30 Minuten")
    levels = [{"Stufe": n, "eisen": 800 * 2 ** (n - 1), "+ lager": 5000} for n in range(1, 5)]
    store = make_item(
        "Lager", costs={"Eisen": 800}, duration="2 Std.", attributes={"levels": levels, "max_level": len(levels)}
    )
    ship = make_item("Scout", "ship", [yard], costs={"Stahl": 20})
    names = "robotics alloys mine steel yard store ship".split()
    return dict(zip(names, (robotics, alloys, mine, steel, yard, store, ship), strict=True))


@pytest.fixture
def plan(member):
    return BuildPlan.objects.create(user=member, name="Werft")


def goal(plan, item, amount=1, planet="", **fields):
    return PlanGoal.objects.create(
        plan=plan, item=item, amount=amount, planet=planet, order=plan.goals.count() + 1, **fields
    )


def make_planet(user, buildings, coords=(3, 42, 3), game_id=1, seen=None, name="Heimat"):
    now = timezone.now()
    planet = MemberPlanet.objects.create(
        user=user,
        game_id=game_id,
        name=name,
        galaxy=coords[0],
        system=coords[1],
        position=coords[2],
        slots=2,
        buildings_seen_at=seen or now,
        queue_seen_at=seen or now,
    )
    for item, count in buildings.items():
        PlanetBuilding.objects.create(planet=planet, item=item, game_id=item.slug, name=item.name, count=count)
        OwnedTech.objects.get_or_create(user=user, item=item)
    return planet


def build(planet, item, hours):
    ends = timezone.now() + timedelta(hours=hours)
    Construction.objects.create(planet=planet, item=item, game_id=item.slug, name=item.name, completes_at=ends)


def result_of(plan):
    return evaluate(plan, timezone.now())


def steps(state):
    return [(step.item.name, step.count) for step in state.steps]


def needs(result):
    return {row.name: row.need for row in result.resources}


def test_prerequisites_come_first_and_are_shared(plan, tree):
    goal(plan, tree["alloys"])
    goal(plan, tree["yard"])
    result = result_of(plan)
    assert steps(result.goals[0]) == [("Robotik", 1), ("Legierungen", 1)]
    assert steps(result.goals[1]) == [("Mine", 1), ("Stahlwerk", 1), ("Werft", 1)]
    assert result.fp == 400
    assert needs(result) == {"Eisen": 1250, "Stahl": 50, "Bevölkerung": 10}
    assert result.build_hours == 4.5
    assert [s.item.name for g in result.goals for s in g.steps if s.ready] == ["Robotik", "Mine"]


def test_a_later_goal_is_covered_by_an_earlier_one(plan, tree):
    goal(plan, tree["alloys"])
    goal(plan, tree["robotics"])
    state = result_of(plan).goals[1]
    assert (state.missing, state.covered, state.done) == (0, 1, False)


def test_amount_is_the_total_on_the_planet(plan, tree, member):
    make_planet(member, {tree["mine"]: 2})
    make_planet(member, {tree["mine"]: 7}, coords=(3, 42, 5), game_id=2)
    goal(plan, tree["mine"], 5, HOME)
    goal(plan, tree["mine"], 6, HOME)
    goal(plan, tree["mine"], 9)
    first, second, third = result_of(plan).goals
    assert (first.have, first.missing) == (2, 3)
    assert (second.covered, second.missing) == (3, 1)
    assert third.done and third.have == 9


def test_construction_counts_as_paid_and_as_done_after_its_end(plan, tree, member):
    planet = make_planet(member, {tree["mine"]: 1}, seen=timezone.now() - timedelta(hours=5))
    build(planet, tree["mine"], hours=-1)
    build(planet, tree["mine"], hours=2)
    build(planet, tree["steel"], hours=2)
    goal(plan, tree["mine"], 4, HOME)
    goal(plan, tree["yard"])
    mines, yard = result_of(plan).goals
    assert (mines.have, mines.running, mines.missing) == (2, 1, 1)
    assert "Stahlwerk" not in dict(steps(yard))
    assert not yard.steps[-1].ready


def test_an_order_only_the_building_list_knows(plan, tree, member):
    planet = make_planet(member, {tree["mine"]: 1})
    planet.buildings.update(in_progress=1)
    planet.queue_seen_at -= timedelta(days=1)
    planet.save()
    goal(plan, tree["mine"], 2, HOME)
    state = result_of(plan).goals[0]
    assert (state.running, state.missing, state.done) == (1, 0, False)


def test_levels_cost_what_the_table_says(plan, tree, member):
    make_planet(member, {tree["store"]: 1})
    goal(plan, tree["store"], 3, HOME)
    result = result_of(plan)
    step = result.goals[0].steps[0]
    assert (step.level_from, step.level_to, step.hours) == (2, 3, 4)
    assert needs(result) == {"Eisen": 1600 + 3200}


def test_level_without_a_planet_means_the_furthest_one(plan, tree, member):
    make_planet(member, {tree["store"]: 1})
    make_planet(member, {tree["store"]: 2}, coords=(3, 42, 5), game_id=2)
    goal(plan, tree["store"], 3)
    state = result_of(plan).goals[0]
    assert (state.have, state.missing) == (2, 1)


def test_total_from_the_building_json(plan, tree, member):
    OwnedTech.objects.create(user=member, item=tree["mine"], count=4, counted_at=timezone.now())
    goal(plan, tree["mine"], 5)
    assert result_of(plan).goals[0].missing == 1


def test_unknown_count_is_said(plan, tree, member):
    OwnedTech.objects.create(user=member, item=tree["mine"])
    goal(plan, tree["mine"], 5)
    goal(plan, tree["mine"], 5, HOME)
    anywhere, home = result_of(plan).goals
    assert anywhere.missing == 4 and "mit 1 gerechnet" in anywhere.notes[0]
    assert home.have == 0 and "mit 0 gerechnet" in home.notes[0]


def test_required_buildings_have_to_be_on_the_planet(plan, tree, member):
    OwnedTech.objects.create(user=member, item=tree["robotics"])
    make_planet(member, {tree["mine"]: 1, tree["steel"]: 1})
    make_planet(member, {tree["mine"]: 1}, coords=(3, 42, 5), game_id=2)
    goal(plan, tree["yard"], planet="3:42:5")
    goal(plan, tree["yard"], planet=HOME)
    colony, home = result_of(plan).goals
    assert steps(colony) == [("Legierungen", 1), ("Stahlwerk", 1), ("Werft", 1)]
    assert [step.ready for step in colony.steps] == [True, True, False]
    assert steps(home) == [("Werft", 1)]  # research counts everywhere


def test_goal_without_a_planet_takes_the_one_that_lacks_least(plan, tree, member):
    make_planet(member, {}, coords=(3, 42, 1), game_id=2, name="Kolonie")
    make_planet(member, {tree["mine"]: 1, tree["steel"]: 1})
    goal(plan, tree["yard"])
    state = result_of(plan).goals[0]
    assert steps(state) == [("Robotik", 1), ("Legierungen", 1), ("Werft", 1)]
    assert "für Heimat," in state.notes[0]  # the name says more than the coordinates


def test_required_building_that_counts_everywhere(plan, tree, member):
    unique = make_item("Komplex", attributes={"limit": 1, "limit_scope": "Spieler"})
    needs_unique = make_item("Anbau", requires=[unique])
    needs_steel = make_item("Stahlkunde", "research", [tree["steel"]], fp=10)
    make_planet(member, {unique: 1, tree["steel"]: 1})
    make_planet(member, {}, coords=(3, 42, 5), game_id=2)
    goal(plan, needs_unique, planet="3:42:5")
    goal(plan, needs_steel)
    first, second = result_of(plan).goals
    assert steps(first) == [("Anbau", 1)]
    assert steps(second) == [("Stahlkunde", 1)]


def test_without_buildings_per_planet_a_building_counts_anywhere(plan, tree, member):
    for name in ("alloys", "steel"):
        OwnedTech.objects.create(user=member, item=tree[name])
    goal(plan, tree["yard"], planet=HOME)
    goal(plan, tree["store"], planet=HOME, done_at=timezone.now())  # says nothing about the others
    assert steps(result_of(plan).goals[0]) == [("Werft", 1)]


def test_new_start_counts_buildings_per_planet(plan, tree):
    plan.from_scratch = True
    goal(plan, tree["steel"], planet="A")
    goal(plan, tree["steel"], planet="B")
    assert steps(result_of(plan).goals[1]) == [("Mine", 1), ("Stahlwerk", 1)]


def test_ships_in_stock(plan, tree, member):
    snapshot = FleetSnapshot.objects.create(user=member, galaxy=3, system=42, position=3, observed_at=timezone.now())
    ShipStock.objects.create(snapshot=snapshot, name="Scout", item=tree["ship"], count=3)
    OwnedTech.objects.create(user=member, item=tree["yard"])
    goal(plan, tree["ship"], 5)
    result = result_of(plan)
    assert steps(result.goals[0]) == [("Scout", 2)]
    assert needs(result) == {"Stahl": 40}


def test_factors_and_missing_resources(plan, tree, member):
    CostFactor.objects.create(
        user=member, item=tree["mine"], government="demokratie", cost=0.5, time=2, observed_at=timezone.now()
    )
    for position, iron in ((3, 30), (5, 10)):
        PlanetStatus.objects.create(
            user=member,
            galaxy=3,
            system=42,
            position=position,
            resources={
                "eisen": {"name": "Eisen", "amount": iron, "per_hour": 5},
                "credits": {"name": "Credits", "amount": 70, "per_hour": 1},
            },
            population_free=4,
            fp_per_hour=50,
            seen_at=timezone.now(),
            is_latest=True,
            paste=Paste.objects.create(submitted_by=member, raw_text=f"x{position}"),
        )
    goal(plan, tree["mine"], 2)
    goal(plan, tree["robotics"])
    result = result_of(plan)
    rows = {row.name: row for row in result.resources}
    iron = rows["Eisen"]
    assert (iron.need, iron.have, iron.missing, iron.per_hour, iron.hours) == (100, 40, 60, 10, 6)
    assert (rows["Stahl"].missing, rows["Stahl"].hours) == (50, None)
    assert rows["Bevölkerung"].have == 8
    assert result.stock.amounts["credits"] == 70
    assert result.build_hours == 12
    assert result.research_hours == 2


def test_new_start_ignores_what_is_there(plan, tree, member):
    make_planet(member, {tree["mine"]: 2, tree["yard"]: 1})
    plan.from_scratch = True
    goal(plan, tree["steel"], planet="Startplanet")
    result = result_of(plan)
    assert steps(result.goals[0]) == [("Mine", 1), ("Stahlwerk", 1)]
    assert result.rate is None and result.resources[0].have is None


def test_ticked_off_by_hand_counts_for_later_goals(plan, tree):
    goal(plan, tree["alloys"], done_at=timezone.now())
    goal(plan, tree["yard"])
    done, yard = result_of(plan).goals
    assert done.done and not done.steps
    assert steps(yard) == [("Mine", 1), ("Stahlwerk", 1), ("Werft", 1)]


def test_pages(member_client, member, tree):
    created = member_client.post(reverse("plan_list") + "?ziel=werft", {"name": "Mein Plan"})
    plan = BuildPlan.objects.get()
    assert plan.user == member
    assert created.url == f"{plan.get_absolute_url()}?ziel=werft"
    assert re.search(r'<option value="werft"[^>]* selected', member_client.get(created.url).content.decode())

    add = reverse("goal_add", args=[plan.pk])
    member_client.post(add, {"item": "werft", "amount": 2, "planet": "3-42-3"})
    member_client.post(add, {"item": "robotik", "amount": 7, "planet": HOME})
    yard, robotics = plan.goals.all()
    assert (yard.amount, yard.planet) == (2, HOME)
    assert (robotics.amount, robotics.planet) == (1, "")

    member_client.post(reverse("goal_move", args=[robotics.pk]), {"richtung": "hoch"})
    assert list(plan.goals.all()) == [robotics, yard]
    member_client.post(reverse("goal_done", args=[robotics.pk]))
    page = member_client.get(plan.get_absolute_url()).content.decode()
    assert "von Hand abgehakt" in page and "1 von 2" in page
    member_client.post(reverse("goal_edit", args=[yard.pk]), {"amount": 3, "planet": ""})
    yard.refresh_from_db()
    assert (yard.amount, yard.planet) == (3, "")
    member_client.post(reverse("goal_delete", args=[yard.pk]))
    assert plan.goals.count() == 1
    member_client.post(reverse("plan_delete", args=[plan.pk]))
    assert not BuildPlan.objects.exists()


def test_a_level_beyond_the_last_is_refused(member_client, plan, tree):
    page = member_client.post(reverse("goal_add", args=[plan.pk]), {"item": "lager", "amount": 9}, follow=True)
    assert "höchstens Stufe 4" in page.content.decode()
    assert not plan.goals.exists()


def test_who_sees_a_plan(client, plan, tree, make_user, admin_user, guest):
    mine = goal(plan, tree["mine"])
    leader = make_user("hc")
    leader.game_rank = leader.GameRank.HC
    leader.save()
    for user, status in ((make_user("anderer"), 403), (guest, 403), (leader, 200), (admin_user, 200)):
        client.force_login(user)
        assert client.get(plan.get_absolute_url()).status_code == status
        for name, pk in (("plan_delete", plan.pk), ("goal_add", plan.pk), ("goal_delete", mine.pk)):
            assert client.post(reverse(name, args=[pk])).status_code == 403
        listed = client.get(reverse("member_plans"))
        assert listed.status_code == status
        assert (plan.get_absolute_url() in listed.content.decode()) == (status == 200)
    assert plan.goals.count() == 1


def test_planner_links_to_the_plans(member_client, tree):
    page = member_client.get(reverse("planner"), {"ziel": "werft"}).content.decode()
    assert reverse("plan_list") + "?ziel=werft" in page


# --- the active plan, copies and templates ----------------------------------------------------------


def test_one_plan_is_active(member_client, member):
    new = reverse("plan_list")
    for data in ({"name": "Eins"}, {"name": "Zwei"}, {"name": "Neustart", "from_scratch": "on"}):
        member_client.post(new, data)
    first, second, scratch = BuildPlan.objects.order_by("pk")
    assert [p.name for p in BuildPlan.objects.filter(is_active=True)] == ["Eins"]  # the first one
    member_client.post(reverse("plan_activate", args=[second.pk]))
    assert [p.name for p in BuildPlan.objects.filter(is_active=True)] == ["Zwei"]
    page = member_client.post(reverse("plan_activate", args=[scratch.pk]), follow=True).content.decode()
    assert "rechnet ab null" in page
    assert [p.name for p in BuildPlan.objects.filter(is_active=True)] == ["Zwei"]
    member_client.post(reverse("plan_delete", args=[second.pk]))
    assert [p.name for p in BuildPlan.objects.filter(is_active=True)] == ["Eins"]  # takes over
    member_client.post(reverse("plan_edit", args=[first.pk]), {"name": "Eins", "from_scratch": "on"})
    assert not BuildPlan.objects.filter(is_active=True).exists()


def test_a_copy_starts_anew(member_client, plan, tree):
    goal(plan, tree["mine"], 5, HOME, done_at=timezone.now())
    goal(plan, tree["robotics"])
    member_client.post(reverse("plan_copy", args=[plan.pk]))
    copy = BuildPlan.objects.exclude(pk=plan.pk).get()
    assert copy.name == "Kopie von Werft"
    assert [(g.item, g.amount, g.planet, g.done_at) for g in copy.goals.all()] == [
        (tree["mine"], 5, HOME, None),
        (tree["robotics"], 1, "", None),
    ]


def test_a_template_shows_goals_but_neither_planets_nor_progress(client, plan, tree, member, make_user, guest):
    make_planet(member, {tree["mine"]: 3}, name="Eisenberg")
    goal(plan, tree["mine"], 5, HOME)
    goal(plan, tree["robotics"], done_at=timezone.now())
    other = make_user("anderer")
    make_planet(other, {tree["mine"]: 1}, coords=(3, 77, 1), game_id=5, name="Fernheim")
    url, copy = plan.get_absolute_url(), reverse("plan_copy", args=[plan.pk])
    client.force_login(other)
    assert client.get(url).status_code == client.post(copy).status_code == 403
    assert "Vorlagen" not in client.get(reverse("plan_list")).content.decode()

    client.force_login(member)
    client.post(reverse("plan_share", args=[plan.pk]))
    client.force_login(other)
    assert "von mitglied: 5 × Mine, Robotik" in client.get(reverse("plan_list")).content.decode()
    page = client.get(url).content.decode()
    assert "Als eigenen Plan übernehmen" in page and "5 × Mine" in page
    assert "Eisenberg" not in page and HOME not in page and "von Hand abgehakt" not in page
    assert "1 vorhanden" in page  # worked out for the member who looks at it
    assert client.post(reverse("goal_delete", args=[plan.goals.first().pk])).status_code == 403
    client.post(copy)
    own = BuildPlan.objects.get(user=other)
    assert (own.name, own.is_active, own.is_template) == ("Werft", True, False)
    assert [(g.amount, g.planet, g.done_at) for g in own.goals.all()] == [(5, "", None), (1, "", None)]
    client.force_login(guest)
    assert client.get(url).status_code == client.post(copy).status_code == 403


def test_the_number_of_plans_is_limited(member_client, plan, monkeypatch):
    monkeypatch.setattr("planning.views.MAX_PLANS", 1)
    page = member_client.post(reverse("plan_copy", args=[plan.pk]), follow=True).content.decode()
    assert "Mehr als 1 Pläne gehen nicht" in page
    member_client.post(reverse("plan_list"), {"name": "Zwei"})
    assert BuildPlan.objects.count() == 1


# --- changing the goals -----------------------------------------------------------------------------


def test_dragged_goals_are_stored_in_their_new_order(member_client, plan, tree, make_user):
    first, second, third = (goal(plan, tree[name]) for name in ("mine", "steel", "yard"))
    foreign = goal(BuildPlan.objects.create(user=make_user("anderer"), name="fremd"), tree["mine"])
    url = reverse("goal_order", args=[plan.pk])
    member_client.post(url, {"ziele": f"{third.pk},{first.pk},{second.pk}"})
    assert list(plan.goals.all()) == [third, first, second]
    # an old page does not know every goal, and nobody moves the goals of others
    member_client.post(url, {"ziele": f"{second.pk},x,{foreign.pk}"})
    assert list(plan.goals.all()) == [second, third, first]
    foreign.refresh_from_db()
    assert foreign.order == 1
    assert member_client.post(reverse("goal_order", args=[foreign.plan_id]), {"ziele": ""}).status_code == 403


def test_a_goal_can_go_to_the_front(member_client, plan, tree):
    first, second, third = (goal(plan, tree[name]) for name in ("mine", "steel", "yard"))
    member_client.post(reverse("goal_move", args=[third.pk]), {"richtung": "anfang"})
    assert list(plan.goals.all()) == [third, first, second]
    member_client.post(reverse("goal_move", args=[third.pk]), {"richtung": "hoch"})  # is first already
    assert list(plan.goals.all()) == [third, first, second]
    member_client.post(reverse("goal_add", args=[plan.pk]), {"item": "lager", "amount": 2, "vorne": 1})
    assert [g.item for g in plan.goals.all()][0] == tree["store"]


def test_quick_add_from_any_page(member_client, member, tree):
    url = reverse("plan_quick_add")
    back = tree["mine"].get_absolute_url()
    response = member_client.post(url, {"item": "mine", "amount": 2, "zurueck": back})
    assert response.url == back
    plan = BuildPlan.objects.get()  # the first plan of a member who had none
    assert (plan.name, plan.is_active, plan.user) == ("Mein Plan", True, member)
    member_client.post(url, {"item": "mine", "amount": 5, "zurueck": back})
    page = member_client.post(url, {"item": "mine", "amount": 3, "zurueck": back}, follow=True).content.decode()
    assert "steht schon in deinem Plan" in page
    assert [(g.item, g.amount) for g in plan.goals.all()] == [(tree["mine"], 5)]  # it only grows
    for elsewhere in ("https://example.org/", "//example.org/", "javascript:alert(1)", ""):
        response = member_client.post(url, {"item": "mine", "amount": 1, "zurueck": elsewhere})
        assert response.url == f"{plan.get_absolute_url()}#ziele"
    assert "Dieses Ziel gibt es nicht." in member_client.post(url, {"item": "x"}, follow=True).content.decode()


# --- pages ------------------------------------------------------------------------------------------


def with_stock(user, **resources):
    values = {
        key: {"name": key.capitalize(), "amount": amount, "per_hour": per_hour}
        for key, (amount, per_hour) in resources.items()
    }
    paste = Paste.objects.create(submitted_by=user, raw_text=f"{user}")
    home = {"galaxy": 3, "system": 42, "position": 3, "fp_per_hour": 50, "is_latest": True}
    PlanetStatus.objects.create(user=user, resources=values, seen_at=timezone.now(), paste=paste, **home)


def test_the_plan_page_says_what_to_do_and_when(member_client, member, plan, tree):
    BuildPlan.objects.update(is_active=True)
    make_planet(member, {tree["mine"]: 1, tree["steel"]: 1})
    with_stock(member, eisen=(500, 10), stahl=(100, 5))
    goal(plan, tree["mine"], 2, HOME)
    goal(plan, tree["yard"], 1, HOME)
    page = member_client.get(plan.get_absolute_url()).content.decode()
    for text in ("Jetzt dran", "Was bremst?", "Zeitplan", "Alle Schritte als Liste", "alles fertig", "auf Heimat"):
        assert text in page, text
    assert "Warten auf Eisen" in page and "Forschen" in page
    assert re.search(r'data-sort="/ausbauplan/\d+/reihenfolge/"', page)
    own = member_client.get(reverse("plan_list")).content.decode()
    home = member_client.get(reverse("home")).content.decode()
    assert "0 von 2 Zielen erreicht" in own and "0 von 2 Zielen erreicht" in home
    assert "Robotik" in home  # can be started right now


def test_a_plan_of_a_new_start_has_no_dates(member_client, member, plan, tree):
    BuildPlan.objects.update(from_scratch=True)
    with_stock(member, eisen=(500, 10))
    goal(plan, tree["mine"], 2, "Startplanet")
    page = member_client.get(plan.get_absolute_url()).content.decode()
    assert "Neustart: ab null geplant" in page and "auf Startplanet" in page
    assert "Zeitplan" not in page and "Jetzt dran" not in page and "Aktiv machen" not in page


def test_leaders_see_who_plans_what(client, leader, member, make_user, plan, tree):
    BuildPlan.objects.update(is_active=True)
    make_planet(member, {})
    with_stock(member, eisen=(500, 10), stahl=(100, 5))
    goal(plan, tree["mine"], 2, HOME)
    idle = BuildPlan.objects.create(user=make_user("anderer"), name="Nur so", from_scratch=True)
    client.force_login(leader)
    page = client.get(reverse("member_plans")).content.decode()
    assert "Werft" in page and "kann jetzt starten" in page and "0 von 1 Zielen" in page
    assert re.search(r"Ohne aktiven Plan:.*anderer.*Nur so.*hc", page)
    assert idle.get_absolute_url() in page
    assert client.get(plan.get_absolute_url()).status_code == 200


def test_the_plan_page_needs_no_more_queries_for_more_goals(
    member_client, member, plan, tree, django_assert_max_num_queries
):
    make_planet(member, {tree["mine"]: 1})
    with_stock(member, eisen=(500, 10), stahl=(100, 5))
    for number in range(20):
        goal(plan, tree["mine"], number + 2, HOME)
        goal(plan, tree["ship"], number + 1)
    with django_assert_max_num_queries(38):
        assert member_client.get(plan.get_absolute_url()).status_code == 200

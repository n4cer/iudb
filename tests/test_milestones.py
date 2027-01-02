"""Milestones of a plan, and the search for an order of the goals that reaches them sooner."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from planning import optimize as optimizer
from planning.catalog import Catalog
from planning.holdings import member_state
from planning.milestones import milestone_states
from planning.models import BuildPlan, Milestone
from planning.optimize import optimize
from planning.outlook import look

from .test_build_plan import HOME, goal, make_item, make_planet, plan, tree  # noqa: F401 (fixtures)
from .test_forecast import stock

pytestmark = pytest.mark.django_db


def milestone(plan, name, *goals, **fields):  # noqa: F811
    entry = Milestone.objects.create(plan=plan, name=name, order=plan.milestones.count() + 1, **fields)
    for member_goal in goals:
        member_goal.milestone = entry
        member_goal.save()
    return entry


def outlook_of(plan, now=None):  # noqa: F811
    now = now or timezone.now()
    return look(plan, list(plan.goals.select_related("item")), member_state(plan.user, now), Catalog(), now)


def states_of(plan):  # noqa: F811
    return milestone_states(outlook_of(plan), list(plan.milestones.all()))


def optimized(plan):  # noqa: F811
    now = timezone.now()
    outlook = outlook_of(plan, now)
    goals = [state.goal for state in outlook.result.goals]
    return optimize(outlook, goals, list(plan.milestones.all()), Catalog(), now, seconds=3)


@pytest.fixture
def research(plan, member):  # noqa: F811
    """Three researches one after the other, 10, 20 and 30 hours long."""
    stock(member, rate=10)
    return [
        goal(plan, make_item(name, "research", fp=fp)) for name, fp in (("Sonde", 100), ("Antrieb", 200), ("Kolo", 300))
    ]


def test_a_milestone_is_reached_with_its_last_goal(plan, research):  # noqa: F811
    today = timezone.localdate()
    milestone(plan, "Früh", research[0], due=today + timedelta(days=5))
    milestone(plan, "Spät", research[1], research[2], due=today)
    milestone(plan, "Leer")
    early, late, empty = states_of(plan)
    assert (round(early.hours), early.in_time, early.days_late) == (10, True, 0)
    assert round(late.hours) == 60 and late.days_late >= 2 and not late.in_time
    assert [number for number, _ in late.goals] == [2, 3]
    assert late.brakes[0][0] == "research"
    assert (empty.open, empty.done, empty.finish, empty.percent) == (False, False, None, 0)


def test_a_milestone_is_done_with_all_goals(plan, research):  # noqa: F811
    research[0].done_at = timezone.now()
    entry = milestone(plan, "Kolonie", research[0], research[1])
    assert (states_of(plan)[0].percent, states_of(plan)[0].open) == (50, True)
    research[1].done_at = timezone.now()
    research[1].milestone = entry
    research[1].save()
    [state] = states_of(plan)
    assert (state.done, state.percent, state.finish) == (True, 100, None)


def test_the_goals_of_the_milestone_come_first(plan, research):  # noqa: F811
    milestone(plan, "Kolonie", research[2])
    found = optimized(plan)
    assert [entry.item.name for entry in found.goals] == ["Kolo", "Sonde", "Antrieb"]
    [change] = found.milestones
    assert (round(change.before.hours), round(change.after.hours), round(change.hours)) == (60, 30, 30)
    assert abs(found.plan_hours) < 0.1  # all three are done at the same time as before
    assert [(shift.goal.item.name, round(shift.hours)) for shift in found.later] == [("Sonde", 30), ("Antrieb", 30)]
    assert [(row.number, row.before) for row in found.rows] == [(1, 3), (2, 1), (3, 2)]
    assert [entry.item.name for entry in plan.goals.all()] == ["Sonde", "Antrieb", "Kolo"]  # nothing is stored


def test_the_first_milestone_counts_most(plan, research):  # noqa: F811
    milestone(plan, "Antrieb", research[1])
    milestone(plan, "Kolonie", research[2])
    assert [entry.item.name for entry in optimized(plan).goals] == ["Antrieb", "Kolo", "Sonde"]


def test_what_helps_the_milestone_goes_before_it(plan, member):  # noqa: F811
    mine = make_item("Mine", costs={"Eisen": 10}, duration="1 Std.", effects=["+100 Eisen"])
    ship = make_item("Kolo", "research", costs={"Eisen": 2000}, fp=10)
    other = make_item("Sonde", "research", costs={"Eisen": 1000}, fp=10)
    make_planet(member, {})
    stock(member, rate=10, eisen=(20, 10))
    first, second, third = goal(plan, other), goal(plan, ship), goal(plan, mine, 1, HOME)
    milestone(plan, "Kolonie", second)
    found = optimized(plan)
    assert found.goals == [third, second, first]
    assert found.milestones[0].hours > 100


def test_deliveries_by_others_are_no_shortcut(plan, member):  # noqa: F811
    """Without the mine nobody makes iron, so it would count as delivered in time."""
    mine = make_item("Mine", costs={"Stahl": 10}, duration="5 Std.", effects=["+100 Eisen"])
    ship = make_item("Kolo", "research", costs={"Eisen": 1000}, fp=10)
    make_planet(member, {})
    stock(member, rate=10, eisen=(0, 0), stahl=(10, 0))
    goal(plan, mine, 1, HOME)
    milestone(plan, "Kolonie", goal(plan, ship))
    outlook = outlook_of(plan)
    assert not outlook.forecast.deliveries
    assert optimized(plan) is None


def test_done_goals_keep_their_place_and_a_good_order_stays(plan, research):  # noqa: F811
    research[1].done_at = timezone.now()
    research[1].save()
    milestone(plan, "Kolonie", research[2])
    assert [entry.item.name for entry in optimized(plan).goals] == ["Kolo", "Antrieb", "Sonde"]
    Milestone.objects.all().delete()
    research[2].refresh_from_db()
    milestone(plan, "Sonde", research[0])
    assert optimized(plan) is None


def test_the_search_respects_its_time(plan, member):  # noqa: F811
    stock(member, rate=10)
    goals = [goal(plan, make_item(f"F{n}", "research", fp=100 + n)) for n in range(25)]
    milestone(plan, "Ziel", goals[-1])
    now = timezone.now()
    outlook = outlook_of(plan, now)
    began = timezone.now()
    found = optimize(outlook, goals, list(plan.milestones.all()), Catalog(), now, seconds=0)
    assert (timezone.now() - began).total_seconds() < 5
    assert found is None or found.milestones[0].hours > 0


# --- pages -------------------------------------------------------------------------------------------


def test_pages(member_client, plan, research):  # noqa: F811
    create = reverse("milestone_create", args=[plan.pk])
    assert "Welche Ziele gehören dazu?" in member_client.get(create).content.decode()
    assert "Bitte mindestens ein Ziel wählen." in member_client.post(create, {"name": "Leer"}).content.decode()
    due = timezone.localdate() + timedelta(days=30)
    done = member_client.post(create, {"name": "Kolonie", "due": due.isoformat(), "goals": [research[2].pk]})
    assert done.url.endswith("#meilensteine")
    member_client.post(create, {"name": "Technik", "goals": [research[0].pk, research[1].pk]})
    colony, technic = plan.milestones.all()
    page = member_client.get(plan.get_absolute_url()).content.decode()
    assert "Kolonie" in page and "rechtzeitig zum" in page and "Weg optimieren" in page

    member_client.post(reverse("milestone_move", args=[technic.pk]), {"richtung": "hoch"})
    member_client.post(reverse("milestone_move", args=[technic.pk]), {"richtung": "hoch"})  # is the first already
    assert list(plan.milestones.all()) == [technic, colony]
    edit = reverse("milestone_edit", args=[technic.pk])
    assert "(bisher: Kolonie)" in member_client.get(edit).content.decode()
    member_client.post(edit, {"name": "Alles", "goals": [research[1].pk, research[2].pk]})
    assert [entry.milestone_id for entry in plan.goals.all()] == [None, technic.pk, technic.pk]
    member_client.post(reverse("milestone_delete", args=[technic.pk]))
    assert plan.goals.count() == 3 and not plan.goals.filter(milestone=technic.pk).exists()


def test_the_new_order_is_shown_and_then_stored(member_client, plan, research, monkeypatch):  # noqa: F811
    url = reverse("plan_optimize", args=[plan.pk])
    assert member_client.get(url).status_code == 302  # no milestone yet
    milestone(plan, "Kolonie", research[2])
    monkeypatch.setattr(optimizer, "IDLE", 20)
    response = member_client.get(url)
    page = response.content.decode()
    assert "1 Tag 6 Std. früher" in page and "Dafür kommt später" in page and "1 Tag 6 Std. später" in page
    order = response.context["found"].order
    member_client.post(reverse("goal_order", args=[plan.pk]), {"ziele": order, "optimiert": "1"})
    assert list(plan.goals.all()) == [research[2], research[0], research[1]]
    assert "Keine bessere Reihenfolge gefunden" in member_client.get(url).content.decode()


def test_only_the_owner_changes_milestones(client, leader, make_user, plan, research):  # noqa: F811
    entry = milestone(plan, "Kolonie", research[2])
    other = BuildPlan.objects.create(user=leader, name="Fremd")
    client.force_login(leader)
    page = client.get(plan.get_absolute_url()).content.decode()
    assert "Kolonie" in page and "Weg optimieren" not in page
    for name, pk in (("milestone_create", plan.pk), ("plan_optimize", plan.pk), ("milestone_edit", entry.pk)):
        assert client.get(reverse(name, args=[pk])).status_code == 403
    for name in ("milestone_move", "milestone_delete"):
        assert client.post(reverse(name, args=[entry.pk])).status_code == 403
    # goals of another plan cannot be taken into an own milestone
    goal(other, research[0].item)
    client.post(reverse("milestone_create", args=[other.pk]), {"name": "X", "goals": [research[0].pk]})
    research[0].refresh_from_db()
    assert research[0].milestone is None and not other.milestones.exists()


def test_a_copy_has_its_own_milestones_and_a_template_shows_none(client, plan, research, make_user):  # noqa: F811
    entry = milestone(plan, "Geheime Kolonie", research[2], due=timezone.localdate())
    copy = plan.copy_for(plan.user)
    [copied] = copy.milestones.all()
    assert copied != entry and (copied.name, copied.due) == (entry.name, entry.due)
    assert [member_goal.milestone for member_goal in copy.goals.all()] == [None, None, copied]
    other = make_user("anderer")
    BuildPlan.objects.filter(pk=plan.pk).update(is_template=True)
    client.force_login(other)
    assert "Geheime Kolonie" not in client.get(plan.get_absolute_url()).content.decode()
    assert not plan.copy_for(other).milestones.exists()


def test_a_new_start_has_milestones_without_dates(member_client, plan, research):  # noqa: F811
    BuildPlan.objects.update(from_scratch=True)
    milestone(plan, "Kolonie", research[2], due=timezone.localdate())
    page = member_client.get(plan.get_absolute_url()).content.decode()
    assert "Kolonie" in page and "Weg optimieren" not in page
    assert member_client.get(reverse("plan_optimize", args=[plan.pk])).status_code == 302

"""Team goals: goals of several parts, who takes them on, how far everybody is, and what is missing."""

import re
from datetime import timedelta
from math import inf
from urllib.parse import parse_qs, urlsplit

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import AuditEvent
from economy.models import PlanetStatus
from ingest.models import Paste
from logistics.models import Order
from planning.models import BuildPlan, PlanGoal, TeamAssignment, TeamGoal, TeamPart
from planning.orders import order_url
from planning.team import Team, goals_with_parts, open_parts, own_open_parts, team_members, team_need
from techtree.models import OwnedTech

from .test_build_plan import goal, make_item, make_planet, result_of

pytestmark = pytest.mark.django_db

PAGE = "/ausbauplan/team/"
EACH, SOME, SUM = TeamPart.Mode.EACH, TeamPart.Mode.SOME, TeamPart.Mode.SUM


@pytest.fixture
def mine():
    return make_item("Mine", costs={"Eisen": 100, "Credits": 5}, duration="3 Std.")


@pytest.fixture
def yard(mine):
    return make_item("Werft", requires=[mine], costs={"Eisen": 1000}, duration="1 Std.")


@pytest.fixture
def robotics():
    return make_item("Robotik", "research", fp=100)


def team_goal(*parts, **fields):
    """An open team goal; each part is (item, fields)."""
    result = TeamGoal.objects.create(**{"title": "Erste Kolonien", **fields})
    for order, (item, values) in enumerate(parts, start=1):
        TeamPart.objects.create(goal=result, order=order, item=item, **values)
    return result


def assign(part, user, **fields):
    return TeamAssignment.objects.create(part=part, user=user, **fields)


def client_page(client, user, url):
    client.force_login(user)
    return client.get(url).content.decode()


def load():
    team = Team(team_members(), timezone.now())
    return team, team.goals(goals_with_parts())


def only_state():
    return load()[1][0]


def only_part():
    return only_state().parts[0]


def add_stock(user, iron, position=3, per_hour=5):
    PlanetStatus.objects.create(
        user=user,
        galaxy=3,
        system=42,
        position=position,
        resources={"eisen": {"name": "Eisen", "amount": iron, "per_hour": per_hour}},
        seen_at=timezone.now(),
        is_latest=True,
        paste=Paste.objects.create(submitted_by=user, raw_text=f"{user} {position}"),
    )


def active_plan(user, *goals):
    """An active plan with (item, amount, planet) as goals."""
    plan = BuildPlan.objects.create(user=user, name=f"Plan von {user}", is_active=True)
    for item, amount, planet in goals:
        goal(plan, item, amount, planet)
    return plan


# --- progress ---------------------------------------------------------------------------------------


def test_a_part_for_everyone(member, make_user, guest, mine):
    other = make_user("anderer")
    inactive = make_user("weg")
    inactive.is_active = False
    inactive.save()
    make_planet(member, {mine: 5})
    make_planet(other, {mine: 2}, coords=(3, 42, 5))
    team_goal((mine, {"amount": 5}))
    part = only_part()
    assert [(m.user.username, m.state.have, m.done) for m in part.members] == [
        ("anderer", 2, False),
        ("mitglied", 5, True),
    ]
    assert (part.done_count, part.wanted, part.percent, part.reached) == (1, 2, 70, False)
    assert part.open_places == 0 and part.takers == []


def test_a_part_for_some_members(member, make_user, yard):
    first = make_user("a")
    make_user("b")
    entry = team_goal((yard, {"mode": SOME, "wanted": 2}), due=timezone.localdate() - timedelta(days=1))
    OwnedTech.objects.create(user=member, item=yard)
    state = only_state()
    assert (state.open_places, state.reached, state.overdue) == (1, False, True)
    assert state.parts[0].percent == 50
    assign(entry.parts.get(), first)
    assert only_state().open_places == 0
    TeamAssignment.objects.update(done_at=timezone.now())
    state = only_state()
    assert state.reached and not state.overdue and state.percent == 100


def test_a_part_of_all_together(member, make_user, mine):
    other = make_user("anderer")
    make_planet(member, {mine: 30})
    make_planet(other, {mine: 20}, coords=(3, 42, 5))
    entry = team_goal((mine, {"amount": 200, "mode": SUM}))
    part = only_part()
    assert (part.have, part.percent, part.reached, part.unpledged) == (50, 25, False, 150)
    assert not any(m.open for m in part.members)  # nobody has promised anything yet
    # "I want to have 120 in the end" counts what is there already
    assign(entry.parts.get(), member, amount=120)
    part = only_part()
    assert (part.pledged, part.unpledged) == (140, 60)
    assert [(m.user, m.state.goal.amount) for m in part.members if m.open] == [(member, 120)]
    TeamPart.objects.update(amount=50)
    assert only_part().reached


def test_a_goal_is_reached_with_all_its_parts(member, mine, yard, robotics):
    OwnedTech.objects.create(user=member, item=robotics)
    make_planet(member, {mine: 5})
    team_goal((robotics, {}), (mine, {"amount": 10}), (yard, {"mode": SOME, "wanted": 1}))
    state = only_state()
    assert (state.done_count, len(state.parts), state.percent, state.reached) == (1, 3, 50, False)
    assert state.people == [(member, False)]
    OwnedTech.objects.create(user=member, item=yard)
    TeamPart.objects.filter(item=mine).update(amount=5)
    state = only_state()
    assert state.reached and state.people == [(member, True)]


def test_a_goal_without_parts_is_not_reached(member):
    team_goal()
    state = only_state()
    assert (state.reached, state.percent, state.finish) == (False, 0, None)


# --- dates from the members' plans ------------------------------------------------------------------


@pytest.fixture
def planners(member, make_user, mine):
    """Two members who both build mines: the first is done after 3 and 6 hours, the other after 3."""
    other = make_user("anderer")
    for user, coords, amount in ((member, (3, 42, 3), 2), (other, (3, 42, 5), 1)):
        make_planet(user, {}, coords=coords)
        add_stock(user, 5000, position=coords[2])
        active_plan(user, (mine, amount, ":".join(map(str, coords))))
    return member, other


@pytest.mark.parametrize(
    ("fields", "hours"),
    [
        ({"amount": 1}, 3),
        ({"amount": 2}, inf),  # the other one plans only one
        ({"amount": 2, "mode": SOME, "wanted": 1}, 6),
        ({"amount": 3, "mode": SUM}, 6),
        ({"amount": 2, "mode": SUM}, 3),
        ({"amount": 4, "mode": SUM}, inf),
    ],
)
def test_when_the_plans_reach_a_part(planners, mine, fields, hours):
    entry = team_goal((mine, fields))
    if fields.get("mode") == SOME:
        assign(entry.parts.get(), planners[0])
    assert round(only_part().hours, 1) == hours


def test_a_goal_is_late_if_the_plans_need_longer(planners, mine):
    entry = team_goal((mine, {"amount": 1}), due=timezone.localdate() + timedelta(days=2))
    state = only_state()
    assert state.finish and not state.late
    TeamGoal.objects.filter(pk=entry.pk).update(due=timezone.localdate(state.finish) - timedelta(days=1))
    assert only_state().late
    PlanGoal.objects.all().delete()
    state = only_state()
    assert state.finish is None and not state.late
    assert [m.user for m in state.parts[0].unplanned] == [planners[1], planners[0]]


# --- the member's own parts -------------------------------------------------------------------------


def test_start_page_names_only_the_members_own_parts(member_client, member, mine, yard, robotics):
    team_goal((mine, {}), (yard, {"mode": SOME, "wanted": 1}), (robotics, {}))
    _, states = load()
    assert [entry.part.item for entry in open_parts(states, member)] == [mine, robotics]
    home = member_client.get(reverse("home")).content.decode()
    assert "Teamziel: Erste Kolonien" in home
    assert "Mine, Robotik · noch nicht in deinem Plan" in home
    active_plan(member, (mine, 1, ""), (robotics, 1, ""))
    OwnedTech.objects.create(user=member, item=robotics)
    make_planet(member, {})
    add_stock(member, 5000)
    home = member_client.get(reverse("home")).content.decode()
    assert "<small>Mine</small>" in home and "noch nicht in deinem Plan" not in home
    OwnedTech.objects.create(user=member, item=mine)
    assert "Teamziel: Erste Kolonien" not in member_client.get(reverse("home")).content.decode()


def test_what_is_open_names_the_members_own_share(member_client, member, mine, robotics):
    entry = team_goal((robotics, {}), (mine, {"amount": 200, "mode": SUM}), due=timezone.localdate())
    assign(entry.parts.get(item=mine), member, amount=120)
    home = member_client.get(reverse("home")).content.decode()
    assert "Robotik, 120 × Mine · noch nicht in deinem Plan" in home
    active_plan(member, (mine, 120, ""))
    make_planet(member, {})
    add_stock(member, 5000)
    assert "120 × Mine · noch nicht alles in deinem Plan" in member_client.get(reverse("home")).content.decode()


def test_a_part_the_others_have_reached_is_not_open_any_more(client, member, leader, make_user, mine, yard):
    """One of three who took it on is not done, but only two are needed; the sum is there as well."""
    first, second = make_user("a"), make_user("b")
    entry = team_goal((yard, {"mode": SOME, "wanted": 2}), (mine, {"amount": 50, "mode": SUM}))
    yards, mines = entry.parts.all()
    make_planet(first, {mine: 50})
    for user in (first, second, member):
        assign(yards, user)
    assign(mines, member, amount=30)
    alone = Team([member], timezone.now())
    assert [entry.part for entry in own_open_parts(alone, member)] == [yards]  # the sum is reached by the first one
    assert "Teamziel: Erste Kolonien" in client_page(client, member, reverse("home"))
    for user in (first, second):
        OwnedTech.objects.create(user=user, item=yard)
    assert own_open_parts(alone, member) == []
    team, states = load()
    assert states[0].reached and open_parts(states, member) == []
    assert (member, True) in states[0].people and not team_need(team, states).rows
    assert "Teamziel: Erste Kolonien" not in client_page(client, member, reverse("home"))
    page = client_page(client, member, entry.get_absolute_url())
    assert "dein Teil" in page and "von Hand abhaken" not in page


def test_taking_on_a_part_puts_it_on_the_plan(member_client, member, mine):
    entry = team_goal((mine, {"amount": 4, "mode": SOME, "wanted": 2}))
    url = reverse("team_part_assign", args=[entry.parts.get().pk])
    page = member_client.post(url, follow=True).content.decode()
    assert "dein Teil" in page
    assert TeamAssignment.objects.get().user == member
    plan = BuildPlan.objects.get()
    assert plan.is_active and [(g.item, g.amount) for g in plan.goals.all()] == [(mine, 4)]
    member_client.post(url)  # twice changes nothing
    assert TeamAssignment.objects.count() == plan.goals.count() == 1
    page = member_client.post(url, {"weg": 1}, follow=True).content.decode()
    assert "ist nicht mehr dein Teil" in page and "In deinem Plan steht das Ziel weiterhin." in page
    assert not TeamAssignment.objects.exists() and plan.goals.exists()


def test_promising_a_share_of_what_all_have_together(member_client, member, mine):
    part = team_goal((mine, {"amount": 200, "mode": SUM})).parts.get()
    url = reverse("team_part_assign", args=[part.pk])
    for wrong in ("", "0", "viele", "-3"):
        member_client.post(url, {"anzahl": wrong})
    assert not TeamAssignment.objects.exists()
    member_client.post(url, {"anzahl": "80"})
    member_client.post(url, {"anzahl": "120"})
    assert TeamAssignment.objects.get().amount == 120
    assert PlanGoal.objects.get().amount == 120  # the goal in the plan grows with it
    member_client.post(url, {"anzahl": "99999"})
    assert TeamAssignment.objects.get().amount == 200
    member_client.post(reverse("team_part_done", args=[part.pk]))
    assert TeamAssignment.objects.get().done_at is None  # the sum cannot be ticked off


def test_ticking_a_part_off(member_client, mine, yard):
    entry = team_goal((mine, {}), (yard, {"mode": SOME, "wanted": 1}))
    for_all, for_one = entry.parts.all()
    member_client.post(reverse("team_part_done", args=[for_one.pk]))
    assert not TeamAssignment.objects.exists()  # not taken on yet
    done = reverse("team_part_done", args=[for_all.pk])
    assert "von dir abgehakt" in member_client.post(done, follow=True).content.decode()
    assert TeamAssignment.objects.get().done_at
    member_client.post(done)
    assert not TeamAssignment.objects.exists()  # it only carried the tick
    member_client.post(reverse("team_part_assign", args=[for_one.pk]))
    for ticked in (True, False):
        member_client.post(reverse("team_part_done", args=[for_one.pk]))
        assert bool(TeamAssignment.objects.get().done_at) is ticked  # still theirs without the tick


def test_a_part_for_everyone_cannot_be_taken_on(member_client, mine):
    part = team_goal((mine, {})).parts.get()
    page = member_client.post(reverse("team_part_assign", args=[part.pk]), follow=True)
    assert "gilt schon für alle" in page.content.decode()
    assert not TeamAssignment.objects.exists()


def test_only_leaders_assign_others(client, member, leader, make_user, guest, mine):
    other = make_user("anderer")
    entry = team_goal((mine, {"mode": SOME, "wanted": 2}))
    url = reverse("team_part_assign", args=[entry.parts.get().pk])
    client.force_login(member)
    assert client.post(url, {"mitglied": other.pk}).status_code == 403
    client.force_login(leader)
    client.post(url, {"mitglied": guest.pk})  # guests do not take part
    assert not TeamAssignment.objects.exists()
    client.post(url, {"mitglied": other.pk})
    assert TeamAssignment.objects.get().user == other
    assert not BuildPlan.objects.exists()  # nobody changes the plan of somebody else
    assert "anderer für „Mine“" in AuditEvent.objects.get(action="teamgoal.assigned").message
    page = client.get(entry.get_absolute_url()).content.decode()
    assert "nicht im aktiven Plan" in page
    client.post(url, {"mitglied": other.pk, "weg": 1})
    assert not TeamAssignment.objects.exists()


# --- own goals become part of a team goal -----------------------------------------------------------


def test_an_own_goal_becomes_a_part_and_others_join(client, member, make_user, mine, yard):
    entry = team_goal((yard, {}))
    url = reverse("team_goal_contribute", args=[entry.pk])
    other = make_user("anderer")
    for user in (member, other):
        plan = active_plan(user, (mine, 5, ""))
        client.force_login(user)
        assert "5 × Mine" in client.get(entry.get_absolute_url()).content.decode()
        client.post(url, {"ziel": plan.goals.get().pk})
    part = entry.parts.get(item=mine)
    assert (part.amount, part.mode, part.wanted, part.order) == (5, SOME, 2, 2)
    assert part.created_by == member
    assert {a.user for a in part.assignments.all()} == {member, other}
    client.post(url, {"ziel": PlanGoal.objects.get(plan__user=other).pk})  # once more changes nothing
    part.refresh_from_db()
    assert part.wanted == 2 and part.assignments.count() == 2


def test_an_own_goal_fills_a_free_place_or_adds_to_the_sum(member_client, member, mine, yard):
    entry = team_goal((mine, {"amount": 5, "mode": SOME, "wanted": 3}), (yard, {"amount": 50, "mode": SUM}))
    mines, yards = entry.parts.all()
    plan = active_plan(member, (mine, 5, ""), (yard, 70, ""))
    for own in plan.goals.all():
        member_client.post(reverse("team_goal_contribute", args=[entry.pk]), {"ziel": own.pk})
    mines.refresh_from_db()
    assert mines.wanted == 3 and mines.assignments.get().amount is None
    assert yards.assignments.get().amount == 50  # not more than the part needs
    assert entry.parts.count() == 2


def test_only_goals_of_the_own_active_plan_can_be_contributed(member_client, member, make_user, mine, yard):
    entry = team_goal((yard, {}))
    foreign = active_plan(make_user("anderer"), (mine, 5, "")).goals.get()
    own = goal(BuildPlan.objects.create(user=member, name="alt"), mine)
    url = reverse("team_goal_contribute", args=[entry.pk])
    for chosen in (foreign.pk, own.pk, "", "x"):
        page = member_client.post(url, {"ziel": chosen}, follow=True).content.decode()
        assert "Bitte ein Ziel aus deinem aktiven Plan wählen." in page
    assert entry.parts.count() == 1


def test_a_contribution_goes_when_its_owner_takes_it_back(client, member, make_user, mine, yard):
    entry = team_goal((yard, {}))
    client.force_login(member)
    plan = active_plan(member, (mine, 5, ""))
    client.post(reverse("team_goal_contribute", args=[entry.pk]), {"ziel": plan.goals.get().pk})
    part = entry.parts.get(item=mine)
    url = reverse("team_part_assign", args=[part.pk])
    helper = assign(part, make_user("anderer"))
    client.post(url, {"weg": 1})
    assert entry.parts.filter(pk=part.pk).exists()  # somebody else has joined
    client.post(url)
    helper.delete()
    client.post(url, {"weg": 1})
    assert not entry.parts.filter(pk=part.pk).exists()


# --- leaders set team goals -------------------------------------------------------------------------


def form(*parts, initial=0, **fields):
    """The form with its parts, as the browser sends it."""
    data = {"title": "Erste Kolonien", "due": "", "note": "", **fields}
    data |= {"teil-TOTAL_FORMS": len(parts), "teil-INITIAL_FORMS": initial}
    for index, part in enumerate(parts):
        values = {"mode": EACH, "wanted": "", "amount": 1, **part}
        data |= {f"teil-{index}-{name}": value for name, value in values.items()}
    return data


def test_a_leader_sets_edits_and_closes_a_goal(client, leader, mine, yard):
    client.force_login(leader)
    data = form(
        {"item": "mine", "amount": 3},
        {"item": "werft", "mode": SOME, "wanted": 2},
        due="2027-01-15",
        note="für alle",
    )
    created = client.post(reverse("team_goal_create"), data)
    entry = TeamGoal.objects.get()
    assert created.url == entry.get_absolute_url()
    assert (entry.title, str(entry.due), entry.note, entry.created_by) == (
        "Erste Kolonien",
        "2027-01-15",
        "für alle",
        leader,
    )
    mines, yards = entry.parts.all()
    assert (mines.item, mines.amount, mines.mode, mines.wanted) == (mine, 3, EACH, None)
    assert (yards.item, yards.amount, yards.mode, yards.wanted) == (yard, 1, SOME, 2)

    edit = reverse("team_goal_edit", args=[entry.pk])
    assert 'value="Erste Kolonien"' in client.get(edit).content.decode()
    data = form(
        {"id": mines.pk, "amount": 40, "mode": SUM},
        {"id": yards.pk, "DELETE": "on"},
        {"item": "mine", "amount": 5},
        initial=2,
        title="Kolonien",
    )
    client.post(edit, data)
    entry.refresh_from_db()
    assert (entry.title, entry.due) == ("Kolonien", None)
    assert [(p.item, p.amount, p.mode) for p in entry.parts.all()] == [(mine, 40, SUM), (mine, 5, EACH)]

    close = reverse("team_goal_close", args=[entry.pk])
    assert "Abgeschlossen" in client.post(close, follow=True).content.decode()
    assert not TeamGoal.objects.open().exists()
    client.post(reverse("team_part_done", args=[entry.parts.last().pk]))
    client.post(edit, form({"item": "mine"}, title="anders"))
    entry.refresh_from_db()
    assert not TeamAssignment.objects.exists() and entry.title == "Kolonien"  # closed goals stay as they are
    client.post(close, {"oeffnen": 1})
    assert TeamGoal.objects.open().exists()
    client.post(reverse("team_goal_delete", args=[entry.pk]))
    assert not TeamGoal.objects.exists()
    actions = AuditEvent.objects.filter(action__startswith="teamgoal.").order_by("pk").values_list("action", flat=True)
    assert [action.partition(".")[2] for action in actions] == ["created", "edited", "closed", "reopened", "deleted"]


@pytest.mark.parametrize(
    ("part", "message"),
    [
        ({}, "Ein Teamziel braucht mindestens einen Teil."),
        ({"item": "gibtsnicht"}, "Dieses Ziel gibt es nicht."),
        ({"item": "mine", "amount": 0}, "Bitte eine Zahl von 1 bis"),
        ({"item": "mine", "mode": SOME, "wanted": 0}, "Bitte mindestens 1 Mitglied angeben."),
        ({"item": "robotik", "mode": SUM}, "Eine Forschung kann man nicht zusammenzählen."),
        ({"item": "lager", "mode": SUM, "amount": 3}, "Stufen kann man nicht zusammenzählen."),
        ({"item": "lager", "amount": 9}, "Lager hat höchstens Stufe 4."),
        ({"item": "bunker", "amount": 1000}, "Bitte eine Stufe von 1 bis 50 angeben."),
    ],
)
def test_parts_that_make_no_sense_are_refused(client, leader, mine, robotics, part, message):
    make_item("Lager", attributes={"levels": [{"Stufe": 1}], "max_level": 4})
    make_item("Bunker", attributes={"levels": [{"Stufe": 1}]})
    client.force_login(leader)
    page = client.post(reverse("team_goal_create"), form(part)).content.decode()
    assert message in page and not TeamGoal.objects.exists()


def test_a_team_goal_from_what_members_plan_already(client, leader, member, make_user, mine, yard):
    """Several single goals become one team goal, and who plans them takes part at once."""
    other = make_user("anderer")
    make_planet(member, {})
    active_plan(member, (mine, 5, "3:42:3"), (mine, 2, ""), (yard, 1, ""))
    active_plan(other, (mine, 5, ""))
    client.force_login(leader)
    page = client.get(reverse("member_plans")).content.decode()
    assert 'name="teil" value="mine"' in page and "anderer" in page
    page = client.get(reverse("team_goal_create"), {"teil": ["mine", "werft"]}).content.decode()
    assert re.search(r'<option value="mine"[^>]* selected', page)
    assert 'name="teil-0-wanted" value="2"' in page and 'name="teil-1-wanted" value="1"' in page

    data = form({"item": "mine", "amount": 5, "mode": SOME, "wanted": 2}, {"item": "werft", "mode": SOME, "wanted": 1})
    page = client.post(reverse("team_goal_create"), data | {"einteilen": "1"}, follow=True).content.decode()
    assert "Gleich eingeteilt, weil es schon auf ihrem Plan steht: anderer, mitglied." in page
    mines, yards = TeamPart.objects.all()
    assert {a.user for a in mines.assignments.all()} == {member, other}
    assert {a.user for a in yards.assignments.all()} == {member}
    client.post(reverse("team_goal_create"), data | {"title": "Ohne"})
    assert not TeamAssignment.objects.filter(part__goal__title="Ohne").exists()


# --- pages ------------------------------------------------------------------------------------------


def test_need_of_all_members(member, make_user, leader, client, mine, yard):
    other = make_user("anderer")
    OwnedTech.objects.create(user=leader, item=yard)
    add_stock(member, 300)
    add_stock(leader, 700, position=9)
    team_goal((yard, {}))
    need = team_need(*load())
    assert [user for user, _, _ in need.rows] == [other, member]
    iron = [key for key, _ in need.names].index("eisen")
    assert need.needed[iron] == 2200
    assert need.missing[iron] == 800  # the stock of the other member is not known
    assert need.without_stock == [other]
    assert need.spare[iron] == [(leader, 700)]
    client.force_login(leader)
    page = client.get(reverse("team_need")).content.decode()
    assert "Fehlt zusammen" in page and "hc 700" in page


def test_the_pages_show_how_far_everybody_is(client, member, leader, make_user, mine, yard):
    make_user("anderer")
    make_planet(member, {mine: 5})
    entry = team_goal(
        (mine, {"amount": 5}), (yard, {"mode": SOME, "wanted": 2}), note="Danach geht es <b>los</b>", created_by=leader
    )
    client.force_login(member)
    page = client.get(PAGE).content.decode()
    assert "Erste Kolonien" in page and "0 von 2 Teilen erreicht" in page and "noch 2 gesucht" in page
    detail = client.get(entry.get_absolute_url()).content.decode()
    assert "1 von 3" in detail and "Ich übernehme das" in detail and "hast du schon" in detail
    assert "&lt;b&gt;los&lt;/b&gt;" in detail
    assert "Bearbeiten" not in detail and "Mitglied einteilen" not in detail
    client.force_login(leader)
    detail = client.get(entry.get_absolute_url()).content.decode()
    assert "Bearbeiten" in detail and "Mitglied einteilen" in detail
    assert "Noch nicht in ihrem aktiven Plan: anderer, hc." in detail


def test_a_reached_goal_offers_to_be_closed(client, leader, member, mine):
    entry = team_goal((mine, {"mode": SOME, "wanted": 1}))
    client.force_login(leader)
    button = '<button type="submit" class="small-button primary">'
    close = f'action="{reverse("team_goal_close", args=[entry.pk])}"'
    page = client.get(entry.get_absolute_url()).content.decode()
    assert button not in page[page.index(close) : page.index(close) + 400]
    OwnedTech.objects.create(user=member, item=mine)
    page = client.get(entry.get_absolute_url()).content.decode()
    assert page.count(close) == 1 and button in page[page.index(close) : page.index(close) + 400]


def test_rights(client, member, guest, leader, mine):
    entry = team_goal((mine, {}))
    client.force_login(member)
    assert client.get(PAGE).status_code == client.get(entry.get_absolute_url()).status_code == 200
    for name, args in (("team_goal_create", []), ("team_goal_edit", [entry.pk]), ("team_need", [])):
        assert client.get(reverse(name, args=args)).status_code == 403
    for name in ("team_goal_close", "team_goal_delete"):
        assert client.post(reverse(name, args=[entry.pk])).status_code == 403
    client.force_login(guest)
    assert client.get(PAGE).status_code == client.get(entry.get_absolute_url()).status_code == 403
    assert client.post(reverse("team_part_done", args=[entry.parts.get().pk])).status_code == 403
    client.force_login(leader)
    assert client.get(reverse("team_need")).status_code == 200
    assert TeamGoal.objects.open().exists()


def test_the_pages_need_no_more_queries_for_more_members(
    client, leader, make_user, mine, yard, django_assert_max_num_queries
):
    for name in ("eins", "zwei", "drei"):
        team_goal((mine, {}), (yard, {"mode": SOME, "wanted": 3}), (mine, {"amount": 90, "mode": SUM}), title=name)
    entry = TeamGoal.objects.first()
    for number in range(12):
        user = make_user(f"m{number}")
        make_planet(user, {mine: 1}, coords=(3, 42, number + 1), game_id=number)
        add_stock(user, 500, position=number + 1)
        active_plan(user, (mine, 4, ""), (yard, 1, ""))
        assign(entry.parts.get(item=yard), user)
    client.force_login(leader)
    for url in (PAGE, entry.get_absolute_url(), reverse("team_need"), reverse("member_plans")):
        with django_assert_max_num_queries(38):
            assert client.get(url).status_code == 200


def test_pages_without_goals(admin_client):
    assert "Noch keine offenen Teamziele" in admin_client.get(PAGE).content.decode()
    assert "Niemand" in admin_client.get(reverse("team_need")).content.decode()


# --- orders for what is missing ---------------------------------------------------------------------


def test_order_for_what_is_missing(member_client, member, mine):
    add_stock(member, 30)
    plan = BuildPlan.objects.create(user=member, name="Minen & mehr")
    PlanGoal.objects.create(plan=plan, item=mine, amount=2, planet="3:42:5")
    url = order_url(result_of(plan), plan.name)
    # credits cannot be sent
    assert parse_qs(urlsplit(url).query) == {"eisen": ["170"], "zweck": ["Minen & mehr"], "ziel": ["3:42:5"]}
    assert "Fehlendes bestellen" in member_client.get(plan.get_absolute_url()).content.decode()
    form = member_client.get(url).context["form"]
    assert form.initial["target"] == "3:42:5" and form.initial["purpose"] == "Minen & mehr"
    assert 170 in form.initial.values()
    assert not Order.objects.exists()
    odd = member_client.get(reverse("order_create"), {"eisen": "-5", "stahl": "viel", "ziel": "nirgends"})
    assert not [key for key in odd.context["form"].initial if key.startswith("res_")]


def test_a_goal_goes_into_a_plan_with_its_amount(member_client, member, mine):
    plan = BuildPlan.objects.create(user=member, name="x")
    query = "?ziel=mine&anzahl=7"
    assert (
        f"{plan.get_absolute_url()}?ziel=mine&amp;anzahl=7"
        in member_client.get(reverse("plan_list") + query).content.decode()
    )
    assert 'value="7" required' in member_client.get(plan.get_absolute_url() + query).content.decode()

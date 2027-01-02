"""MCP tools for build plans and team goals: same numbers and same rights as the pages."""

import pytest
from django.utils import timezone

from accounts.models import ApiToken
from core.models import SiteSettings
from mcp.tools import TOOLS, Context, ToolError
from planning.models import BuildPlan, Milestone, TeamAssignment, TeamGoal, TeamPart

from .test_build_plan import HOME, goal, make_planet, plan, tree, with_stock  # noqa: F401 (fixtures)
from .test_mcp import _setup, call, token  # noqa: F401 (fixtures)

pytestmark = pytest.mark.django_db


def ask(user, name, **args):
    """The tool as another member, without a token."""
    return TOOLS[name].run(Context(user=user, site=SiteSettings.load(), base_url=lambda path: path), args)


@pytest.fixture
def active(plan, tree, member):  # noqa: F811
    BuildPlan.objects.update(is_active=True)
    make_planet(member, {tree["mine"]: 1, tree["steel"]: 1})
    with_stock(member, eisen=(500, 10), stahl=(100, 5))
    goal(plan, tree["mine"], 2, HOME)
    goal(plan, tree["yard"], 1, HOME)
    plan.refresh_from_db()
    return plan


def test_own_plans(token, active):  # noqa: F811
    [row] = call(token, "build_plans")["plans"]
    assert (row["id"], row["name"], row["active"]) == (active.pk, "Werft", True)
    assert (row["goals"], row["goals_done"]) == (2, 0) and row["finish_at"]
    now = {run["step"]: run for run in row["now"]}
    assert set(now) == {"Mine", "Robotik"} and now["Mine"]["planet"] == "Heimat"
    assert now["Mine"]["first_costs"] == {"Eisen": 100, "Stahl": 50, "Bevölkerung": 10}


def test_one_plan_with_its_steps(token, active):  # noqa: F811
    result = call(token, "build_plans", {"id": active.pk})
    mine, yard = result["goals"]
    assert (mine["have"], mine["wanted"], mine["planet"]) == (1, 2, "Heimat")
    assert [step["step"] for step in yard["steps"]] == ["Robotik", "Legierungen", "Werft"]
    assert yard["finish_at"] == result["finish_at"] == yard["steps"][-1]["ends_at"]
    iron = next(row for row in result["resources"] if row["name"] == "Eisen")
    assert (iron["need"], iron["have"], iron["missing"]) == (1100, 500, 600)
    assert result["total_fp"] == 400 and result["progress_of"] == "mitglied"
    assert any(part["what"] == "Warten auf Eisen" for part in result["time_goes_into"])


def test_new_start_and_empty_plan(token, plan, tree):  # noqa: F811
    assert call(token, "build_plans", {"id": plan.pk})["goals"] == []
    BuildPlan.objects.update(from_scratch=True)
    goal(plan, tree["yard"])
    result = call(token, "build_plans", {"id": plan.pk})
    assert result["finish_at"] is None and result["now"] == [] and result["progress_of"] is None
    assert result["goals"][0]["steps"][-1]["step"] == "Werft"


def test_who_sees_a_plan(token, active, make_user, leader, guest):  # noqa: F811
    other = make_user("anderer")
    with pytest.raises(ToolError, match="nur das Mitglied selbst"):
        ask(other, "build_plans", id=active.pk)
    assert ask(other, "build_plans", scope="templates")["plans"] == []
    with pytest.raises(ToolError, match="nur Admins"):
        ask(other, "build_plans", scope="members")
    seen = ask(leader, "build_plans", id=active.pk)
    assert seen["progress_of"] == "mitglied" and seen["suggestions"] == []
    members = {row["member"]: row for row in ask(leader, "build_plans", scope="members")["members"]}
    assert members["mitglied"]["active_plan"]["id"] == active.pk and members["anderer"]["active_plan"] is None
    for name in ("build_plans", "team_goals", "team_need"):
        with pytest.raises(ToolError, match="Gäste"):
            ask(guest, name)
    assert "gibt es nicht" in call(token, "build_plans", {"id": 9999})
    assert "ganze Zahl" in call(token, "build_plans", {"id": "x"})
    assert "scope" in call(token, "build_plans", {"scope": "x"})


def test_a_template_shows_neither_planets_nor_progress(active, make_user):
    BuildPlan.objects.update(is_template=True)
    other = make_user("anderer")
    [row] = ask(other, "build_plans", scope="templates")["plans"]
    assert row["goals"] == ["2 × Mine", "Werft"] and "active" not in row
    seen = ask(other, "build_plans", id=active.pk)
    assert seen["progress_of"] == "anderer" and "active" not in seen
    assert [(g["have"], g["planet"]) for g in seen["goals"]] == [(0, None), (0, None)]
    assert "Heimat" not in str(seen) and HOME not in str(seen)


@pytest.fixture
def colonies(tree):  # noqa: F811
    result = TeamGoal.objects.create(title="Erste Kolonien", due=timezone.localdate())
    TeamPart.objects.create(goal=result, order=1, item=tree["yard"])
    TeamPart.objects.create(goal=result, order=2, item=tree["steel"], mode="some", wanted=2)
    TeamPart.objects.create(goal=result, order=3, item=tree["mine"], amount=10, mode="sum")
    return result


def test_team_goals(token, active, colonies, member, make_user):  # noqa: F811
    other = make_user("anderer")
    TeamAssignment.objects.create(part=colonies.parts.get(mode="sum"), user=member, amount=4)
    result = call(token, "team_goals")
    [row] = result["goals"]
    everyone, some, together = row["parts"]
    assert row["title"] == "Erste Kolonien" and not row["reached"] and "members" not in everyone
    assert everyone["members_wanted"] == 2 and everyone["without_plan"] == ["anderer"]
    assert (some["members_done"], some["open_places"]) == (1, 1)
    assert (together["have"], together["pledged"], together["unpledged"]) == (1, 4, 6)
    assert together["taken_by"] == ["mitglied"]
    assert [(m["what"], m["in_active_plan"]) for m in result["mine"]] == [("Werft", True), ("4 × Mine", False)]

    detail = call(token, "team_goals", {"id": colonies.pk})
    states = {m["member"]: m for m in detail["goals"][0]["parts"][0]["members"]}
    assert states["mitglied"]["finish_at"] and states["anderer"]["finish_at"] is None
    assert detail["my_need"]["fp"] == 400
    assert [m["what"] for m in ask(other, "team_goals")["mine"]] == ["Werft"]

    TeamGoal.objects.update(closed_at=timezone.now())
    assert call(token, "team_goals")["goals"] == []
    assert call(token, "team_goals", {"id": colonies.pk})["goals"][0]["closed_at"]
    assert "gibt es nicht" in call(token, "team_goals", {"id": 9999})


def test_team_need(token, active, colonies, leader):  # noqa: F811
    assert "nur Admins" in call(token, "team_need")
    key = ApiToken.create(user=leader, name="MCP")[1]
    result = call(key, "team_need")
    iron = next(row for row in result["resources"] if row["name"] == "Eisen")
    # mitglied: Werft 1000, 500 in stock; hc: Mine, Stahlwerk and Werft, stock not known
    assert (iron["need"], iron["missing"]) == (2250, 500)
    assert result["stock_unknown"] == ["hc"] and {m["member"] for m in result["members"]} == {"hc", "mitglied"}
    TeamGoal.objects.all().delete()
    assert call(key, "team_need")["members"] == []


def test_milestones_of_a_plan(token, active):  # noqa: F811
    entry = Milestone.objects.create(plan=active, name="Erste Werft")
    active.goals.filter(item__name="Werft").update(milestone=entry)
    result = call(token, "build_plans", {"id": active.pk})
    [row] = result["milestones"]
    assert (row["milestone"], row["goals"], row["done"], row["due"]) == ("Erste Werft", ["Werft"], False, None)
    assert row["finish_at"] == result["goals"][1]["finish_at"]

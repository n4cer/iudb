"""MCP write tools for the planning: the member's own plan and own parts of team goals."""

import pytest
from django.utils import timezone

from accounts.models import ApiToken, AuditEvent
from planning import changes
from planning.models import BuildPlan, PlanGoal, TeamAssignment, TeamGoal, TeamPart
from techtree.models import TechItem

from .test_build_plan import tree  # noqa: F401 (fixture)
from .test_mcp import call
from .test_mcp_planning import colonies  # noqa: F401 (fixture)
from .test_mcp_write import _write_allowed, token  # noqa: F401 (fixtures)

pytestmark = pytest.mark.django_db


def goals():
    return list(PlanGoal.objects.values_list("item__name", "amount", "planet"))


def test_add_a_goal(token, tree, member, monkeypatch):  # noqa: F811
    found = call(token, "add_plan_goal", {"name": "mine", "amount": 3, "planet": "3:42:3"})
    plan = BuildPlan.objects.get()
    assert plan.user == member and plan.is_active and found["plan"]["id"] == plan.pk and found["changed"]
    assert goals() == [("Mine", 3, "3:42:3")]

    # the same again changes nothing, more raises the amount
    assert not call(token, "add_plan_goal", {"name": "Mine", "amount": 2, "planet": "3:42:3"})["changed"]
    assert call(token, "add_plan_goal", {"name": "Mine", "amount": 5, "planet": "3:42:3"})["changed"]
    assert goals() == [("Mine", 5, "3:42:3")]
    events = AuditEvent.objects.filter(action="plan.goal_added")
    assert events.count() == 2 and events[0].message.endswith("(per MCP)")

    monkeypatch.setattr(changes, "MAX_GOALS", 1)
    assert "Mehr als 1 Ziele" in call(token, "add_plan_goal", {"name": "Robotik"})
    assert len(goals()) == 1


def test_wrong_goals_change_nothing(token, tree):  # noqa: F811
    TechItem.objects.create(name="Scout", slug="scout-forschung", kind="research")
    assert "nicht eindeutig" in call(token, "add_plan_goal", {"name": "Scout"})
    assert "Nichts mit" in call(token, "add_plan_goal", {"name": "Gibtsnicht"})
    assert "höchstens Stufe 4" in call(token, "add_plan_goal", {"name": "Lager", "amount": 5})
    for amount in (0, "viele", True, None):
        assert isinstance(call(token, "add_plan_goal", {"name": "Mine", "amount": amount}), str), amount
    assert "kind" in call(token, "add_plan_goal", {"name": "Mine", "kind": "x"})
    assert not BuildPlan.objects.exists()
    assert call(token, "add_plan_goal", {"name": "Scout", "kind": "ship"})["goal"] == "Scout"
    assert PlanGoal.objects.get().item.kind == "ship"


def test_take_and_release_a_part(token, tree, colonies, member, make_user):  # noqa: F811
    parts = {part["for"]: part["part_id"] for part in call(token, "team_goals")["goals"][0]["parts"]}
    assert "für alle Mitglieder" in call(token, "take_team_part", {"part_id": parts["Jeder"]})
    assert "wie viele" in call(token, "take_team_part", {"part_id": parts["Alle zusammen"]})
    assert "nur bei" in call(token, "take_team_part", {"part_id": parts["Einige"], "amount": 2})
    assert "gibt es nicht" in call(token, "take_team_part", {"part_id": 9999})
    assert not TeamAssignment.objects.exists() and not PlanGoal.objects.exists()

    assert call(token, "take_team_part", {"part_id": parts["Einige"]})["in_active_plan"]
    # no more than the part needs
    assert call(token, "take_team_part", {"part_id": parts["Alle zusammen"], "amount": 40})["pledged"] == 10
    assert goals() == [("Stahlwerk", 1, ""), ("Mine", 10, "")]
    assert set(TeamAssignment.objects.values_list("user", flat=True)) == {member.pk}

    other = TeamAssignment.objects.create(part_id=parts["Einige"], user=make_user("anderer"))
    found = call(token, "release_team_part", {"part_id": parts["Einige"]})
    assert found["released"] == "Stahlwerk" and found["still_in_active_plan"]
    assert list(TeamPart.objects.get(pk=parts["Einige"]).assignments.all()) == [other]
    assert "nicht übernommen" in call(token, "release_team_part", {"part_id": parts["Einige"]})
    actions = set(AuditEvent.objects.values_list("action", flat=True))
    assert {"teamgoal.taken", "teamgoal.released"} <= actions

    TeamGoal.objects.update(closed_at=timezone.now())
    assert "abgeschlossen" in call(token, "take_team_part", {"part_id": parts["Einige"]})
    assert "abgeschlossen" in call(token, "release_team_part", {"part_id": parts["Alle zusammen"]})


def test_an_own_contribution_goes_when_nobody_else_joined(token, tree, colonies, member):  # noqa: F811
    part = TeamPart.objects.create(goal=colonies, item=tree["store"], mode="some", wanted=1, created_by=member)
    TeamAssignment.objects.create(part=part, user=member)
    assert call(token, "release_team_part", {"part_id": part.pk})["released"] == "Lager"
    assert not TeamPart.objects.filter(pk=part.pk).exists()


def test_change_move_and_remove_goals(token, tree, member):  # noqa: F811
    plan = BuildPlan.objects.create(user=member, name="Ausbau")
    ids = [plan.add(tree[name], 2, "3:42:3").pk for name in ("mine", "steel", "yard")]
    listed = call(token, "build_plans", {"id": plan.pk})["goals"]
    assert [row["goal_id"] for row in listed] == ids

    found = call(token, "change_plan_goal", {"goal_id": ids[0], "amount": 7})
    assert found["changed"] and found["plan"]["goals"][0] == {"goal_id": ids[0], "goal": "7 × Mine", "planet": "3:42:3"}
    assert call(token, "change_plan_goal", {"goal_id": ids[0], "planet": ""})["plan"]["goals"][0]["planet"] is None
    assert not call(token, "change_plan_goal", {"goal_id": ids[0], "amount": 7})["changed"]
    assert goals()[0] == ("Mine", 7, "")
    assert "angeben" in call(token, "change_plan_goal", {"goal_id": ids[0]})
    assert isinstance(call(token, "change_plan_goal", {"goal_id": ids[0], "amount": 0}), str)

    moved = call(token, "move_plan_goal", {"goal_id": ids[2], "position": 1})
    assert [row["goal_id"] for row in moved["plan"]["goals"]] == [ids[2], ids[0], ids[1]]
    assert not call(token, "move_plan_goal", {"goal_id": ids[2], "position": 1})["changed"]
    assert "nur 3 Ziele" in call(token, "move_plan_goal", {"goal_id": ids[2], "position": 4})
    assert "position" in call(token, "move_plan_goal", {"goal_id": ids[2], "position": 0})

    removed = call(token, "remove_plan_goal", {"goal_id": ids[0]})
    assert removed["removed"] == "7 × Mine"
    assert [row["goal_id"] for row in removed["plan"]["goals"]] == [ids[2], ids[1]]
    assert "nicht" in call(token, "remove_plan_goal", {"goal_id": ids[0]})
    actions = sorted(AuditEvent.objects.values_list("action", flat=True))
    assert actions == ["plan.goal_changed"] * 2 + ["plan.goal_moved", "plan.goal_removed"]


def test_goals_of_others_stay(client, token, tree, make_user, leader):  # noqa: F811
    plan = BuildPlan.objects.create(user=make_user("anderer"), name="Fremd", is_template=True)
    foreign = plan.add(tree["mine"], 2)
    leads = ApiToken.create(user=leader, name="MCP")[1]
    for key in (token, leads):  # leaders may look at the plan, but not change it either
        assert "goal_id" not in call(key, "build_plans", {"id": plan.pk})["goals"][0]
        for name, more in (("change", {"amount": 9}), ("move", {"position": 1}), ("remove", {})):
            assert "in deinen Plänen nicht" in call(key, f"{name}_plan_goal", {"goal_id": foreign.pk, **more})
    assert goals() == [("Mine", 2, "")]

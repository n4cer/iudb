"""MCP tools for milestones and the order of a plan: only the member's own, and only where writing is allowed."""

from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from accounts.models import ApiToken, AuditEvent
from core.models import SiteSettings
from mcp.tools import TOOLS, Context
from planning import changes
from planning import optimize as optimizer
from planning.models import BuildPlan, Milestone

from .test_build_plan import plan, tree  # noqa: F401 (fixtures)
from .test_mcp import call
from .test_mcp_write import _write_allowed, token  # noqa: F401 (fixtures)
from .test_milestones import milestone, research  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db

WRITE = {"set_plan_order", "add_milestone", "change_milestone", "remove_milestone"}


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    cache.clear()  # the limit per minute
    monkeypatch.setattr(optimizer, "IDLE", 20)


def order(plan):  # noqa: F811
    return list(plan.goals.values_list("pk", flat=True))


def test_from_a_milestone_to_the_new_order(token, plan, research):  # noqa: F811
    ids = [goal.pk for goal in research]
    assert "offenen Meilenstein" in call(token, "optimize_plan", {"plan_id": plan.pk})
    due = (timezone.localdate() + timedelta(days=9)).isoformat()
    added = call(token, "add_milestone", {"plan_id": plan.pk, "name": "Kolonie", "goal_ids": [ids[2]], "due": due})
    [row] = added["plan"]["milestones"]
    assert row == {"milestone_id": added["milestone_id"], "milestone": "Kolonie", "due": due, "goal_ids": [ids[2]]}
    assert call(token, "build_plans", {"id": plan.pk})["milestones"][0]["milestone_id"] == added["milestone_id"]

    found = call(token, "optimize_plan", {"plan_id": plan.pk})
    assert found["found"] and round(found["milestones"][0]["hours_sooner"]) == 30
    assert [(row["goal"], round(row["hours_later"])) for row in found["later"]] == [("Sonde", 30), ("Antrieb", 30)]
    assert [(row["position"], row["position_before"]) for row in found["order"]] == [(1, 3), (2, 1), (3, 2)]
    assert order(plan) == ids  # nothing is stored yet

    wanted = {"plan_id": plan.pk, "goal_ids": found["goal_ids"]}
    assert call(token, "set_plan_order", wanted)["changed"]
    assert order(plan) == [ids[2], ids[0], ids[1]]
    assert not call(token, "set_plan_order", wanted)["changed"]
    assert call(token, "optimize_plan", {"plan_id": plan.pk})["found"] is False
    assert "eine Minute warten" in call(token, "optimize_plan", {"plan_id": plan.pk})
    actions = sorted(AuditEvent.objects.values_list("action", flat=True))
    assert actions == ["plan.milestone_added", "plan.sorted"]


def test_an_order_may_be_partial_but_not_wrong(token, plan, research):  # noqa: F811
    ids = [goal.pk for goal in research]
    for wrong in ([ids[1], 9999], [], "x", [str(ids[0])], [True]):
        assert isinstance(call(token, "set_plan_order", {"plan_id": plan.pk, "goal_ids": wrong}), str)
    assert order(plan) == ids
    call(token, "set_plan_order", {"plan_id": plan.pk, "goal_ids": [ids[1]]})
    assert order(plan) == [ids[1], ids[0], ids[2]]


def test_change_and_remove_a_milestone(token, plan, research):  # noqa: F811
    first = milestone(plan, "Technik", research[0], due=timezone.localdate())
    second = milestone(plan, "Kolonie", research[2])

    def change(**args):
        return call(token, "change_milestone", {"milestone_id": second.pk, **args})

    assert [row["milestone"] for row in change(position=1)["plan"]["milestones"]] == ["Kolonie", "Technik"]
    assert not change(position=1)["changed"]
    found = change(name="Erste Kolonie", goal_ids=[research[0].pk, research[2].pk])["plan"]["milestones"]
    assert [(row["milestone"], len(row["goal_ids"])) for row in found] == [("Erste Kolonie", 2), ("Technik", 0)]
    assert found[1]["due"]
    assert change(due="2027-03-01")["plan"]["milestones"][0]["due"] == "2027-03-01"
    assert change(due="")["plan"]["milestones"][0]["due"] is None

    before = list(Milestone.objects.values())
    for wrong in ({}, {"name": ""}, {"due": "bald"}, {"goal_ids": [9999]}, {"name": "X", "position": 3}):
        assert isinstance(change(**wrong), str)
    assert list(Milestone.objects.values()) == before

    assert call(token, "remove_milestone", {"milestone_id": first.pk})["removed"] == "Technik"
    assert list(plan.milestones.all()) == [second] and len(order(plan)) == 3


def test_a_new_milestone_needs_room_and_goals(token, member, plan, research, monkeypatch):  # noqa: F811
    args = {"plan_id": plan.pk, "name": "Kolonie", "goal_ids": [research[2].pk]}
    assert "nur 1" in call(token, "add_milestone", {**args, "position": 2})
    empty = BuildPlan.objects.create(user=member, name="Leer")
    assert "zuerst Ziele" in call(token, "add_milestone", {**args, "plan_id": empty.pk})
    assert not Milestone.objects.exists()
    call(token, "add_milestone", args)
    found = call(token, "add_milestone", {**args, "name": "Vorher", "goal_ids": [research[0].pk], "position": 1})
    assert [row["milestone"] for row in found["plan"]["milestones"]] == ["Vorher", "Kolonie"]
    monkeypatch.setattr(changes, "MAX_MILESTONES", 2)
    assert "Mehr als 2" in call(token, "add_milestone", args)


def test_plans_of_others_stay(plan, research, leader):  # noqa: F811
    entry = milestone(plan, "Kolonie", research[2])
    BuildPlan.objects.update(is_template=True)
    key = ApiToken.create(user=leader, name="MCP")[1]
    ids = [research[2].pk]
    assert "milestone_id" not in call(key, "build_plans", {"id": plan.pk})["milestones"][0]
    assert "keiner von deinen" in call(key, "optimize_plan", {"plan_id": plan.pk})
    assert "keiner von deinen" in call(key, "set_plan_order", {"plan_id": plan.pk, "goal_ids": ids})
    assert "keiner von deinen" in call(key, "add_milestone", {"plan_id": plan.pk, "name": "X", "goal_ids": ids})
    for name, more in (("change_milestone", {"name": "X"}), ("remove_milestone", {})):
        assert "in deinen Plänen nicht" in call(key, name, {"milestone_id": entry.pk, **more})
    # goals of another plan cannot be taken into an own milestone
    own = BuildPlan.objects.create(user=leader, name="Eigener")
    own.add(research[0].item)
    assert isinstance(call(key, "add_milestone", {"plan_id": own.pk, "name": "X", "goal_ids": ids}), str)
    assert list(Milestone.objects.values_list("name", "plan")) == [("Kolonie", plan.pk)]


def test_writing_has_to_be_allowed(member, guest):
    site = SiteSettings.load()
    site.allow_mcp_write = False
    tools = {name for name, tool in TOOLS.items() if tool.available(Context(member, site, str))}
    assert "optimize_plan" in tools and not WRITE & tools
    site.allow_mcp_write = True
    assert not any(TOOLS[name].available(Context(guest, site, str)) for name in WRITE)
    assert all(TOOLS[name].available(Context(member, site, str)) for name in WRITE)

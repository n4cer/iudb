"""Moving the first team goals (one item each) into goals with parts: planning 0003 to 0005."""

from datetime import timedelta

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from planning.models import BuildPlan, TeamAssignment, TeamGoal
from techtree.models import TechItem


def migrate(*targets):
    """Migrate the app back or forth and return the models of that time."""
    executor = MigrationExecutor(connection)
    targets = targets or [node for node in executor.loader.graph.leaf_nodes() if node[0] == "planning"]
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


@pytest.fixture
def before(transactional_db):
    yield migrate(("planning", "0002_team_goals"))
    migrate()  # also after a failure, for the tests that follow


def test_old_team_goals_and_plans_move_over(before, make_user):
    now, due = timezone.now(), timezone.localdate()
    Goal, Assignment, Plan = (
        before.get_model("planning", name) for name in ("TeamGoal", "TeamAssignment", "BuildPlan")
    )
    one, two, three = (make_user(name).pk for name in ("eins", "zwei", "drei"))
    mine = TechItem.objects.create(name="Mine", slug="mine", kind="building").pk
    long = TechItem.objects.create(name="x" * 100, slug="lang", kind="building").pk
    first = Goal.objects.create(item_id=mine, amount=10, wanted=2, due=due, note="los", created_by_id=one)
    Goal.objects.create(item_id=mine, amount=1, closed_at=now)
    Goal.objects.create(item_id=long, amount=100_000)
    Assignment.objects.create(goal=first, user_id=two, done_at=now)
    Assignment.objects.create(goal=first, user_id=three)
    # the plan changed last becomes the active one, but no new start
    for user, name, scratch, days in (
        (one, "neuer", False, 2),
        (one, "alt", False, 5),
        (one, "Neustart", True, 1),
        (two, "nur", True, 1),
    ):
        plan = Plan.objects.create(user_id=user, name=name, from_scratch=scratch)
        Plan.objects.filter(pk=plan.pk).update(updated_at=now - timedelta(days=days))

    migrate()

    goals = {goal.title: goal for goal in TeamGoal.objects.prefetch_related("parts")}
    assert set(goals) == {"10 × Mine", "Mine", "100000 × " + "x" * 91}
    goal = goals["10 × Mine"]
    assert (goal.due, goal.note, goal.created_by.username, goal.closed_at) == (due, "los", "eins", None)
    part = goal.parts.get()
    assert (part.item_id, part.amount, part.mode, part.wanted, part.created_by_id) == (mine, 10, "some", 2, one)
    taken = TeamAssignment.objects.order_by("user__username")
    assert [(a.part, a.user.username, a.amount, a.done_at) for a in taken] == [
        (part, "drei", None, None),
        (part, "zwei", None, now),
    ]
    assert goals["Mine"].closed_at == now and goals["Mine"].parts.get().mode == "each"
    assert [(plan.user.username, plan.name) for plan in BuildPlan.objects.filter(is_active=True)] == [("eins", "neuer")]

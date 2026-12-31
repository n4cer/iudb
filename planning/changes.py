"""Changes to plans and team goals that a member makes, shared by the pages and the MCP tools."""

from __future__ import annotations

from dataclasses import dataclass

from django.db import transaction

from techtree.models import TechItem

from .models import BuildPlan, PlanGoal, TeamAssignment, TeamPart

MAX_GOALS = 60


class PlanningError(Exception):
    """Nothing was changed; the message is German."""


@dataclass
class PlanChange:
    """What became of something that was to go on the active plan."""

    plan: BuildPlan
    text: str
    changed: bool = True
    refused: bool = False  # the plan is full


def put_on_active_plan(user, item: TechItem, amount: int, planet: str = "") -> PlanChange:
    """Put something on the member's active plan; a member without a plan gets a first one. A goal
    that is there already only grows."""
    plan = BuildPlan.objects.active_or_new(user)
    goal = plan.goals.filter(item=item, planet=planet, done_at=None).first()
    if goal is None and plan.goals.count() >= MAX_GOALS:
        return PlanChange(plan, f"Mehr als {MAX_GOALS} Ziele pro Plan gehen nicht.", changed=False, refused=True)
    if goal is None:
        plan.add(item, amount, planet)
        return PlanChange(plan, f"„{item.name}“ steht jetzt in deinem Plan „{plan.name}“.")
    if goal.amount < amount:
        goal.amount = amount
        goal.save(update_fields=["amount"])
        plan.save(update_fields=["updated_at"])
        return PlanChange(plan, f"„{item.name}“ steht schon in deinem Plan, jetzt mit {amount}.")
    return PlanChange(plan, f"„{item.name}“ steht schon in deinem Plan „{plan.name}“.", changed=False)


def move_goal(goal: PlanGoal, index: int) -> bool:
    """Put a goal at this place of its plan, counted from 0; False if it does not change anything."""
    with transaction.atomic():
        goals = list(goal.plan.goals.all())
        before = goals.index(goal)
        if index == before or not 0 <= index < len(goals):
            return False
        goals.insert(index, goals.pop(before))
        goal.plan.sort(goals)
    return True


def delete_goal(goal: PlanGoal) -> None:
    goal.delete()
    goal.plan.save(update_fields=["updated_at"])


def _check_part(part: TeamPart) -> None:
    if part.goal.closed_at:
        raise PlanningError("Dieses Teamziel ist schon abgeschlossen.")
    if part.for_everyone:
        raise PlanningError("Dieser Teil gilt schon für alle Mitglieder.")


def take_part(part: TeamPart, user, amount: int | None = None) -> TeamAssignment:
    """``user`` takes on a part; ``amount`` is how many they want to have in the end, for a part of
    all together. It does not go on their plan by itself."""
    _check_part(part)
    if part.together and not amount:
        raise PlanningError("Bitte angeben, wie viele du beisteuerst.")
    amount = min(amount, part.amount) if part.together else None
    return TeamAssignment.objects.update_or_create(part=part, user=user, defaults={"amount": amount})[0]


def give_back_part(part: TeamPart, user) -> bool:
    """``user`` no longer does the part; returns whether they had taken it on."""
    _check_part(part)
    deleted, _ = TeamAssignment.objects.filter(part=part, user=user).delete()
    if part.created_by_id == user.pk and not user.can_manage_members and not part.assignments.exists():
        part.delete()  # the member's own contribution, and nobody else joined
    return bool(deleted)


def still_planned(part: TeamPart, user) -> bool:
    """Whether the active plan of the member has the item of the part as an open goal."""
    goals = PlanGoal.objects.filter(plan__user=user, plan__is_active=True, item=part.item_id, done_at=None)
    return goals.exists()

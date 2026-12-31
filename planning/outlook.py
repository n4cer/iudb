"""Plans with their evaluation and schedule, for one member or for many at once."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from django.db.models import Prefetch

from .catalog import Catalog
from .evaluate import Evaluation, evaluate_goals
from .forecast import Forecast, Held, Run, forecast, hold
from .holdings import MemberState
from .models import BuildPlan, PlanGoal
from .supply import Supply, supplies

PASSES = 5  # a transport that arrives late moves other orders, and what they need


@dataclass
class Outlook:
    plan: BuildPlan | None  # None: only what is under construction
    result: Evaluation
    forecast: Forecast | None  # None for a new start
    supplies: list[Supply] = field(default_factory=list)  # what the planets lack for their next orders
    pooled: Forecast | None = None  # as if transports took no time, to compare other plans with

    @property
    def percent(self) -> int:
        return self.result.percent

    @property
    def finish(self) -> datetime | None:
        return self.forecast.finish if self.forecast and self.result.open_goals else None

    @property
    def current(self) -> list[Run]:
        return self.forecast.current if self.forecast else []

    @property
    def coming(self) -> list[Run]:
        return self.forecast.coming if self.forecast else []

    @property
    def brakes(self) -> list[tuple[str, str, float]]:
        """What takes the longest on the way to the last goal, and what it waits for the longest if
        that is something else: (CSS class, label, hours)."""
        parts = sorted(self.forecast.split() if self.forecast else [], key=lambda part: -part[2])
        waiting = next((part for part in parts[1:] if part[0] == "wait"), None)
        return parts[:1] + ([waiting] if waiting else [])


def compare(goals: list[PlanGoal], member: MemberState | None, catalog: Catalog, now: datetime) -> Forecast | None:
    """The schedule of other goals or another stock, to compare with ``Outlook.pooled``."""
    return forecast(evaluate_goals(member, goals, catalog), catalog, now)


def look(plan: BuildPlan | None, goals: list[PlanGoal], member: MemberState | None, catalog: Catalog, now) -> Outlook:
    result = evaluate_goals(member, goals, catalog)
    timed = pooled = forecast(result, catalog, now)
    if pooled is None:
        return Outlook(plan, result, None)
    held: Held = {}
    found, late = supplies(timed, member, catalog, plan.name if plan else "")
    for _ in range(PASSES):
        later = {key: hours for key, hours in late.items() if hours > held.get(key, 0) + 0.01}
        if not later:
            break
        held |= later
        timed = hold(pooled, result, catalog, held)
        found, late = supplies(timed, member, catalog, plan.name if plan else "")
    return Outlook(plan, result, timed, found, pooled)


def with_goals(plans):
    """Load the goals with the plans, so that many plans need no more queries than one."""
    return plans.prefetch_related(Prefetch("goals", PlanGoal.objects.select_related("item")))


def active_outlooks(states: dict[int, MemberState], catalog: Catalog, now: datetime) -> dict[int, Outlook]:
    """The active plan of each member by user id. A member without one still has an outlook: what
    they have under construction."""
    active = with_goals(BuildPlan.objects.filter(user__in=list(states), is_active=True).order_by("-pk"))
    plans = {plan.user_id: plan for plan in active}
    result = {}
    for user_id, member in states.items():
        plan = plans.get(user_id)
        result[user_id] = look(plan, list(plan.goals.all()) if plan else [], member, catalog, now)
    return result

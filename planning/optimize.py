"""Looks for an order of the goals that reaches the milestones of a plan sooner.

Only the order changes: no goal is added, dropped or altered. Each order is worked out like the plan
itself (``outlook.compare``), which takes some milliseconds, so this is a search with a time limit: it
finds a good order, not always the best one.

The milestones count in their order: an hour for one is worth ``STEP`` hours for the next. The end of the
plan and the other goals count a little, so that nothing is put off for no reason. An order that would
need more from others, or leaves more warnings, does not count.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from datetime import datetime

from .catalog import Catalog
from .changes import PlanningError
from .forecast import FAR, Forecast
from .holdings import MemberState
from .milestones import MilestoneState, milestone_states
from .models import BuildPlan, Milestone, PlanGoal
from .outlook import Outlook, compare, look
from .team import Team

SECONDS = 8  # a web worker is busy for this long
STEP = 4
WHOLE_PLAN, EACH_GOAL = 0.02, 0.005
IDLE = 250  # tries without a better order before the search ends early
MIN_HOURS = 1  # what is worth changing the order for
SHIFT = 6  # hours; goals that move by less are not listed


@dataclass
class Shift:
    """A goal that is reached at another time than before."""

    goal: PlanGoal
    hours: float  # positive: later


@dataclass
class MilestoneChange:
    before: MilestoneState
    after: MilestoneState

    @property
    def hours(self) -> float | None:
        """How much sooner, negative: later; None without both dates."""
        if self.before.hours is None or self.after.hours is None:
            return None
        return self.before.hours - self.after.hours


@dataclass
class Row:
    """A goal in the new order."""

    goal: PlanGoal
    number: int
    before: int

    @property
    def moved_up(self) -> bool:
        return self.number < self.before


@dataclass
class Optimized:
    before: Outlook
    after: Outlook
    milestones: list[MilestoneChange]
    goals: list[PlanGoal]  # all goals of the plan in the new order
    rows: list[Row] = field(default_factory=list)  # those that are open
    later: list[Shift] = field(default_factory=list)  # by their delay, the longest first

    @property
    def order(self) -> str:
        """For the form that stores it, see ``views.goal_order``."""
        return ",".join(str(goal.pk) for goal in self.goals)

    @property
    def plan_hours(self) -> float:
        """How much sooner the whole plan is done, negative: later."""
        return self.before.forecast.end - self.after.forecast.end


class _Search:
    def __init__(self, goals, milestones, member, catalog, now, seconds: float):
        self.goals, self.member, self.catalog, self.now = goals, member, catalog, now
        self.until = time.monotonic() + seconds
        self.ids = [milestone.pk for milestone in milestones]
        self.costs: dict[tuple[int, ...], float] = {}
        first = compare(goals, member, catalog, now)
        self.undated = self._undated(first)
        self.deliveries, self.notes = first.deliveries, self._notes(first)
        # What is done or under construction already has its date; it keeps its place in the list.
        self.slots = [i for i, state in enumerate(first.goals) if not state.done and (state.missing or state.covered)]
        self.start = tuple(self.slots)
        self.costs[self.start] = self._price(first)

    @staticmethod
    def _undated(forecast: Forecast) -> int:
        return sum(end >= FAR for end in forecast.ends)

    @staticmethod
    def _notes(forecast: Forecast) -> dict[str, int]:
        return {icon: sum(hint.icon == icon for hint in forecast.hints) for icon in ("warning", "box")}

    def _price(self, forecast: Forecast) -> float:
        ends: dict[int, float] = {}
        for state, end in zip(forecast.goals, forecast.ends, strict=True):
            pk = state.goal.milestone_id
            ends[pk] = max(ends.get(pk, 0), min(end, FAR))
        cost = sum(ends.get(pk, 0) / STEP**rank for rank, pk in enumerate(self.ids))
        dated = [min(end, FAR) for end in forecast.ends]
        return cost + WHOLE_PLAN * max(dated) + EACH_GOAL * sum(dated) / len(dated)

    def arranged(self, order: tuple[int, ...]) -> list[PlanGoal]:
        """All goals, with the open ones in this order."""
        result = list(self.goals)
        for slot, index in zip(self.slots, order, strict=True):
            result[slot] = self.goals[index]
        return result

    def cost(self, order: tuple[int, ...]) -> float:
        """Infinite for an order that does not count."""
        if order not in self.costs:
            forecast = compare(self.arranged(order), self.member, self.catalog, self.now)
            notes = self._notes(forecast)
            fair = (
                self._undated(forecast) <= self.undated
                and all(n <= self.deliveries.get(key, 0) for key, n in forecast.deliveries.items())
                and all(notes[icon] <= self.notes[icon] for icon in notes)
            )
            self.costs[order] = self._price(forecast) if fair else math.inf
        return self.costs[order]

    @property
    def late(self) -> bool:
        return time.monotonic() >= self.until

    def _pulled(self, wanted: list[int]) -> tuple[int, ...]:
        """These goals first, and before them one by one what makes them finish sooner."""
        rest = [index for index in self.start if index not in wanted]
        front: list[int] = []
        best = tuple(wanted + rest)
        while rest and not self.late:
            tries = []
            for index in rest:
                if self.late:
                    break
                others = [other for other in rest if other != index]
                tries.append((tuple([index, *front, *wanted, *others]), index))
            if not tries:
                break
            order, index = min(tries, key=lambda entry: self.cost(entry[0]) if not self.late else math.inf)
            if order not in self.costs or self.costs[order] >= self.cost(best):
                break
            best = order
            front.insert(0, index)
            rest.remove(index)
        return best

    def run(self) -> tuple[int, ...]:
        if len(self.start) < 2:
            return self.start
        ranks = {pk: rank for rank, pk in enumerate(self.ids)}
        rank = {index: ranks.get(self.goals[index].milestone_id, len(ranks)) for index in self.start}
        wanted = [index for index in self.start if rank[index] == min(rank.values())]
        starts = [self.start, tuple(sorted(self.start, key=rank.get)), self._pulled(wanted)]
        current = best = min(starts, key=self.cost)

        # Move one goal at a time; now and then accept a worse order, to get away from a dead end.
        chance, idle, began = random.Random(1), 0, time.monotonic()
        span = max(self.until - began, 0.001)
        while idle < IDLE and not self.late:
            idle += 1
            order = list(current)
            index = order.pop(chance.randrange(len(order)))
            order.insert(chance.randrange(len(order) + 1), index)
            order = tuple(order)
            worse = self.cost(order) - self.cost(current)
            heat = max(6 * (1 - (time.monotonic() - began) / span) ** 2, 0.01)
            if worse <= 0 or chance.random() < math.exp(-worse / heat):
                current = order
            if self.cost(order) < self.cost(best) - 0.01:
                best, idle = order, 0
        return self._calm(best)

    def _calm(self, best: tuple[int, ...]) -> tuple[int, ...]:
        """Put goals back behind the one they followed before where that costs nothing, so that the
        member finds their plan again."""
        limit = self.cost(best) + 0.05
        for before, index in zip((None, *self.start), self.start, strict=False):
            order = [other for other in best if other != index]
            order.insert(0 if before is None else order.index(before) + 1, index)
            if self.cost(tuple(order)) <= limit:
                best = tuple(order)
        return best


def optimize(
    before: Outlook,
    goals: list[PlanGoal],
    milestones: list[Milestone],
    catalog: Catalog,
    now: datetime,
    seconds: float = SECONDS,
) -> Optimized | None:
    """A better order for the open milestones, None if there is none worth the change. ``before`` is the
    outlook of the plan as it is. Transports are left out while searching, but not in the comparison."""
    member: MemberState | None = before.result.member
    states = milestone_states(before, milestones)
    wanted = [state.milestone for state in states if state.open]
    if member is None or before.forecast is None or not wanted:
        return None
    search = _Search(goals, wanted, member, catalog, now, seconds)
    order = search.run()
    if order == search.start:
        return None
    arranged = search.arranged(order)
    after = look(before.plan, arranged, member, catalog, now)
    if search._price(before.forecast) - search._price(after.forecast) <= 0:
        return None
    changes = [
        MilestoneChange(old, new)
        for old, new in zip(states, milestone_states(after, milestones), strict=True)
        if old.open
    ]
    # the first milestone that moves decides; a gain further down must not hide a loss above it
    moved = next((c.hours for c in changes if c.hours is not None and abs(c.hours) >= MIN_HOURS), 0)
    dated = any(c.before.hours is None and c.after.hours is not None for c in changes)
    if moved <= 0 and not dated:
        return None
    result = Optimized(before, after, changes, arranged)
    places = {id(goal): number for number, goal in enumerate(goals, start=1)}
    ends = dict(zip(map(id, goals), before.forecast.ends, strict=True))
    for number, (state, end) in enumerate(zip(after.result.goals, after.forecast.ends, strict=True), start=1):
        if state.done:
            continue
        result.rows.append(Row(state.goal, number, places[id(state.goal)]))
        delay = end - ends[id(state.goal)]
        if SHIFT <= delay < FAR:
            result.later.append(Shift(state.goal, delay))
    result.later.sort(key=lambda shift: -shift.hours)
    return result


def optimize_plan(plan: BuildPlan, now: datetime) -> Optimized | None:
    """``optimize`` for a stored plan with its owner's newest data, for the page and the MCP tool."""
    goals, milestones = list(plan.goals.select_related("item")), list(plan.milestones.all())
    team = Team([plan.user], now)
    outlook = look(plan, goals, None if plan.from_scratch else team.states[plan.user_id], team.catalog, now)
    if outlook.forecast is None or not any(state.open for state in milestone_states(outlook, milestones)):
        raise PlanningError("Zum Optimieren braucht der Plan einen offenen Meilenstein und Termine.")
    return optimize(outlook, goals, milestones, team.catalog, now)

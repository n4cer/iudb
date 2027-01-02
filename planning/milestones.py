"""The milestones of a plan: how far each is, when it is reached and whether that is in time."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from django.utils import timezone

from .evaluate import GoalState
from .forecast import FAR, at
from .models import Milestone
from .outlook import Outlook


@dataclass
class MilestoneState:
    milestone: Milestone
    goals: list[tuple[int, GoalState]] = field(default_factory=list)  # (number in the plan, goal)
    hours: float | None = None  # from now until the last goal is reached; None: not known
    finish: datetime | None = None
    brakes: list[tuple[str, str, float]] = field(default_factory=list)  # what its last goal spends the time on

    @property
    def done(self) -> bool:
        return bool(self.goals) and all(state.done for _, state in self.goals)

    @property
    def open(self) -> bool:
        return bool(self.goals) and not self.done

    @property
    def percent(self) -> int:
        if not self.goals:
            return 0
        percent = sum(state.percent for _, state in self.goals) // len(self.goals)
        return percent if self.done else min(percent, 99)

    @property
    def done_count(self) -> int:
        return sum(state.done for _, state in self.goals)

    @property
    def days_late(self) -> int:
        """Days between the wished date and the forecast, 0 if it is in time or has no dates."""
        if self.done or not self.finish or not self.milestone.due:
            return 0
        return max((timezone.localdate(self.finish) - self.milestone.due).days, 0)

    @property
    def in_time(self) -> bool:
        return bool(self.open and self.finish and self.milestone.due and not self.days_late)


def milestone_states(outlook: Outlook, milestones: list[Milestone]) -> list[MilestoneState]:
    """In the order of the milestones. Dates only if the plan has a forecast."""
    states = {milestone.pk: MilestoneState(milestone) for milestone in milestones}
    forecast, last = outlook.forecast, {}
    for index, goal in enumerate(outlook.result.goals):
        state = states.get(goal.goal.milestone_id)
        if state is None:
            continue
        state.goals.append((index + 1, goal))
        if forecast and not goal.done:
            end = forecast.ends[index]
            if state.hours is None or end > state.hours:
                state.hours, last[state.milestone.pk] = end, index
    for pk, index in last.items():
        state = states[pk]
        if state.hours < FAR:
            state.finish, state.brakes = at(forecast.now, state.hours), forecast.split(index)[:2]
        else:
            state.hours = None
    return list(states.values())

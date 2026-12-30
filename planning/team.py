"""Team goals: how far each part is, who takes on what, and when the members' plans get there.

A part is for every member, for some of them, or for all together (``TeamPart.Mode``). The progress
comes from the same evaluation as in a plan, the dates from the members' active plans.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import cached_property
from math import inf

from django.contrib.auth import get_user_model
from django.db.models import Prefetch
from django.utils import timezone

from .catalog import POPULATION, Catalog
from .evaluate import Evaluation, GoalState, evaluate_goals, progress
from .forecast import FAR, at
from .holdings import member_states
from .models import PlanGoal, TeamAssignment, TeamGoal, TeamPart
from .outlook import Outlook, active_outlooks


def as_goal(part: TeamPart, assignment: TeamAssignment | None) -> PlanGoal:
    """The part as a goal of one member (not stored), for the same evaluation as in a plan."""
    amount, done_at = part.amount, None
    if assignment is not None and part.together:
        amount = assignment.amount or amount
    elif assignment is not None:
        done_at = assignment.done_at
    return PlanGoal(item=part.item, amount=amount, done_at=done_at)


@dataclass
class MemberPart:
    """How far one member is with a part."""

    user: object
    goal: TeamGoal
    part: TeamPart
    state: GoalState
    assignment: TeamAssignment | None
    team: Team
    reached: bool = False  # the part as a whole, even if this member's share is not

    @property
    def outlook(self) -> Outlook:
        return self.team.outlooks[self.user.pk]

    @property
    def responsible(self) -> bool:
        """The member is to do it: it is for everyone, or they took it on."""
        return self.part.for_everyone or self.assignment is not None

    @property
    def done(self) -> bool:
        return self.state.done

    @property
    def open(self) -> bool:
        return self.responsible and not self.done and not self.reached

    @cached_property
    def hours(self) -> float:
        """Until the member's active plan gets there; ``inf`` if it does not."""
        return self.outlook.forecast.when(self.state)[0]

    @property
    def planned(self) -> bool:
        return self.hours < inf

    @property
    def finish(self) -> datetime | None:
        return at(self.outlook.forecast.now, self.hours)


@dataclass
class PartState:
    part: TeamPart
    members: list[MemberPart] = field(default_factory=list)

    @property
    def wanted(self) -> int:
        """How many members have to have it."""
        return len(self.members) if self.part.for_everyone else self.part.wanted or 1

    @property
    def done_count(self) -> int:
        return sum(member.done for member in self.members)

    @property
    def have(self) -> int:
        """What all members have together."""
        return sum(member.state.have for member in self.members)

    @property
    def reached(self) -> bool:
        if self.part.together:
            return self.have >= self.part.amount
        return self.wanted > 0 and self.done_count >= self.wanted

    @property
    def percent(self) -> int:
        if self.reached:
            return 100
        if self.part.together:
            return 100 * self.have // self.part.amount
        # of some members those who took it on count, the furthest first
        rates = sorted((m.state.percent for m in self.members if m.responsible or m.done), reverse=True)
        return min(sum(rates[: self.wanted]) // max(self.wanted, 1), 99)

    @property
    def takers(self) -> list[MemberPart]:
        """Members who took it on; for a part of everyone nobody has to."""
        return [] if self.part.for_everyone else [m for m in self.members if m.assignment is not None]

    @property
    def open_places(self) -> int:
        """How many members are still to be found, for a part of some members."""
        if self.part.mode != TeamPart.Mode.SOME:
            return 0
        return max(self.wanted - sum(m.done or m.assignment is not None for m in self.members), 0)

    @property
    def pledged(self) -> int:
        """What the members have or want to have, for a part of all together."""
        return sum(max(m.state.have, (m.assignment.amount or 0) if m.assignment else 0) for m in self.members)

    @property
    def unpledged(self) -> int:
        return max(self.part.amount - self.pledged, 0) if self.part.together else 0

    @property
    def unplanned(self) -> list[MemberPart]:
        """Members who are to do it, but whose active plan does not get there."""
        return [m for m in self.members if m.open and not m.planned]

    @property
    def hours(self) -> float:
        """Until the active plans of the members have completed the part; ``inf`` if they do not."""
        if self.reached:
            return 0
        if self.part.together:
            total = self.have
            arrivals = [
                entry[:2]
                for member in self.members
                for entry in member.outlook.forecast.arrivals.get(self.part.item_id, ())
            ]
            for time, count in sorted(arrivals):
                total += count
                if total >= self.part.amount:
                    return time
            return inf
        times = sorted(m.hours for m in self.members if m.responsible or m.done)
        return times[self.wanted - 1] if 0 < self.wanted <= len(times) else inf

    def of(self, user) -> MemberPart | None:
        return next((member for member in self.members if member.user.pk == user.pk), None)


@dataclass
class TeamGoalState:
    goal: TeamGoal
    now: datetime
    parts: list[PartState] = field(default_factory=list)

    @property
    def today(self) -> date:
        return timezone.localdate(self.now)

    @property
    def reached(self) -> bool:
        return bool(self.parts) and all(part.reached for part in self.parts)

    @property
    def done_count(self) -> int:
        return sum(part.reached for part in self.parts)

    @property
    def percent(self) -> int:
        """Average of the parts."""
        return sum(part.percent for part in self.parts) // len(self.parts) if self.parts else 0

    @property
    def finish(self) -> datetime | None:
        """When the active plans of the members have completed all parts; None if they do not."""
        hours = max((part.hours for part in self.parts), default=FAR)
        return None if self.reached else at(self.now, hours)

    @property
    def overdue(self) -> bool:
        return self.goal.due is not None and self.goal.due < self.today and not self.reached

    @property
    def late(self) -> bool:
        """The plans get there, but only after the date."""
        return bool(self.goal.due and self.finish and timezone.localdate(self.finish) > self.goal.due)

    @property
    def open_places(self) -> int:
        return sum(part.open_places for part in self.parts)

    @property
    def people(self) -> list[tuple[object, bool]]:
        """(member, whether they are done) of all who take part, the busy ones first."""
        open_, done = {}, {}
        for part in self.parts:
            for member in part.members:
                if member.open:
                    open_[member.user.pk] = member.user
                elif member.responsible:
                    done[member.user.pk] = member.user
        finished = [(user, True) for pk, user in done.items() if pk not in open_]
        return [(user, False) for user in open_.values()] + finished


def team_members() -> list:
    """Active members and admins, not guests."""
    User = get_user_model()
    return list(User.objects.filter(is_active=True, role__in=(User.Role.ADMIN, User.Role.MEMBER)).order_by("username"))


def goals_with_parts(goals=None):
    """Team goals with everything their pages need; without ``goals`` the open ones."""
    goals = TeamGoal.objects.open() if goals is None else goals
    parts = TeamPart.objects.select_related("item").prefetch_related("assignments")
    return goals.select_related("created_by").prefetch_related(Prefetch("parts", parts))


class Team:
    """Members with what they have and plan, loaded once with the same queries for one or for many."""

    def __init__(self, members: list, now: datetime, catalog: Catalog | None = None):
        self.members, self.now = members, now
        self.catalog = catalog or Catalog()
        self.states = member_states(members, now)

    @cached_property
    def outlooks(self) -> dict[int, Outlook]:
        return active_outlooks(self.states, self.catalog, self.now)

    def _part(self, goal: TeamGoal, part: TeamPart) -> PartState:
        assignments = {assignment.user_id: assignment for assignment in part.assignments.all()}
        result = PartState(part)
        for user in self.members:
            assignment = assignments.get(user.pk)
            state = progress(self.states[user.pk].have, as_goal(part, assignment))
            result.members.append(MemberPart(user, goal, part, state, assignment, self))
        reached = result.reached
        for member in result.members:
            member.reached = reached
        return result

    def goals(self, goals) -> list[TeamGoalState]:
        return [TeamGoalState(goal, self.now, [self._part(goal, part) for part in goal.parts.all()]) for goal in goals]


def open_parts(states: list[TeamGoalState], user) -> list[MemberPart]:
    """What the member still has to do for the team goals."""
    mine = [part.of(user) for state in states for part in state.parts]
    return [entry for entry in mine if entry is not None and entry.open]


def own_open_parts(team: Team, user) -> list[MemberPart]:
    """The same for all open team goals, if ``team`` is only the member. The others are loaded as well
    if the member took something on, because a part can be reached without the member's share."""
    mine = open_parts(team.goals(goals_with_parts()), user)
    shared = {entry.goal.pk: entry.goal for entry in mine if not entry.part.for_everyone}
    if not shared:
        return mine
    everybody = Team(team_members(), team.now, team.catalog)
    reached = {state.part.pk for goal in everybody.goals(shared.values()) for state in goal.parts if state.reached}
    return [entry for entry in mine if entry.part.pk not in reached]


@dataclass
class TeamNeed:
    """What all members together still need for their team goals."""

    names: list[tuple[str, str]] = field(default_factory=list)  # (key, name) of the resources
    rows: list[tuple[object, Evaluation, list]] = field(default_factory=list)  # (member, result, cells)
    needed: list[int] = field(default_factory=list)
    missing: list[int] = field(default_factory=list)
    spare: list[list[tuple[object, int]]] = field(default_factory=list)  # who has more than they need, most first
    without_stock: list = field(default_factory=list)  # members whose stock is not known


def team_need(team: Team, states: list[TeamGoalState]) -> TeamNeed:
    result = TeamNeed()
    needs: dict[int, Evaluation] = {}
    needed, missing = Counter(), Counter()
    for user in team.members:
        goals = [entry.state.goal for entry in open_parts(states, user)]
        if not goals:
            continue
        need = needs[user.pk] = evaluate_goals(team.states[user.pk], goals, team.catalog)
        if not need.stock.planets:
            result.without_stock.append(user)
        for row in need.resources:
            needed[row.key] += row.need
            missing[row.key] += row.missing or 0
    result.names = [(key, name) for key, name in team.catalog.resources.items() if needed[key]]
    for key, _ in result.names:
        result.needed.append(needed[key])
        result.missing.append(missing[key])
        result.spare.append(_spare(team, needs, key))
    for user in team.members:
        if user.pk in needs:
            cells = {row.key: row for row in needs[user.pk].resources}
            result.rows.append((user, needs[user.pk], [cells.get(key) for key, _ in result.names]))
    return result


def _spare(team: Team, needs: dict[int, Evaluation], key: str) -> list[tuple[object, int]]:
    """Who has more of a resource than their own team goals need."""
    if key == POPULATION:
        return []
    found = []
    for user in team.members:
        rows = needs[user.pk].resources if user.pk in needs else []
        own = next((row.need for row in rows if row.key == key), 0)
        left = round(team.states[user.pk].stock.amounts.get(key, 0) - own)
        if left > 0:
            found.append((user, left))
    return sorted(found, key=lambda entry: -entry[1])[:3]

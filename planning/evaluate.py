"""Works out a build plan: which steps are still open, what they cost and what is missing.

The goals are taken in their order. A prerequisite is added in front of the first goal that needs
it and counts as there for the later ones; a building only on the same planet (``Requirements``).
Buildings under construction and the running research cost nothing any more. Not included, because the
game's rules are not known well enough: costs that rise with the number of a building and planet
features. When the steps can be done is worked out in ``planning.forecast``.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from techtree.costs import apply_factor, duration_hours
from techtree.models import Resource, TechItem

from .catalog import POPULATION, Catalog, has_levels
from .holdings import Holdings, MemberState, Stock, member_state, place_key, planet_place
from .models import BuildPlan, PlanGoal
from .requirements import Requirements

MAX_PARTS = 12  # a large number is split into this many shares at most


@dataclass
class Part:
    """What is ordered at once: one building, one level, or a share of a large number."""

    count: int
    spend: dict[str, int]  # resource key -> amount
    hours: float


@dataclass
class Step:
    item: TechItem
    count: int = 1
    place: str = ""  # where it is built; "" where it does not matter or is not known
    costs: list[tuple[str, int]] = field(default_factory=list)  # (resource name, amount)
    spend: dict[str, int] = field(default_factory=dict)  # the same by resource key
    fp: int = 0
    hours: float = 0  # build time, one after the other
    unknown: bool = False  # neither costs nor FP known
    ready: bool = False  # all requirements are there now
    is_goal: bool = False
    level_from: int | None = None  # buildings with levels: first and last level to build
    level_to: int | None = None
    parts: list[Part] = field(default_factory=list)

    @property
    def title(self) -> str:
        """ "3 × Mine", "Lager Stufe 2–4", "Robotik"."""
        if self.level_to:
            levels = f"{self.level_from}–{self.level_to}" if self.level_from != self.level_to else self.level_to
            return f"{self.item.name} Stufe {levels}"
        return f"{self.count} × {self.item.name}" if self.count > 1 else self.item.name


@dataclass
class GoalState:
    goal: PlanGoal
    levels: bool = False
    have: int = 0
    running: int = 0
    covered: int = 0  # from earlier goals of the plan
    missing: int = 0
    place: str = ""  # where the prerequisites are counted
    planet: str = ""  # name of the planet the goal is for, or its coordinates
    steps: list[Step] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def done(self) -> bool:
        return self.goal.done_at is not None or self.have >= self.goal.amount

    @property
    def percent(self) -> int:
        """How much of the amount is there."""
        return 100 if self.done else min(100 * self.have // max(self.goal.amount, 1), 99)

    @property
    def prerequisites(self) -> list[Step]:
        return [step for step in self.steps if not step.is_goal]


@dataclass
class ResourceRow:
    key: str
    name: str
    need: int
    have: float | None
    per_hour: float | None

    @property
    def missing(self) -> int | None:
        return None if self.have is None else max(round(self.need - self.have), 0)

    @property
    def hours(self) -> float | None:
        """Until the production has made up for what is missing."""
        if not self.missing or not self.per_hour or self.per_hour <= 0:
            return None
        return self.missing / self.per_hour

    @property
    def percent(self) -> int:
        """How much of the need is in stock."""
        return min(round(100 * (self.have or 0) / self.need), 100) if self.need else 100


@dataclass
class Evaluation:
    goals: list[GoalState] = field(default_factory=list)
    resources: list[ResourceRow] = field(default_factory=list)
    stock: Stock = field(default_factory=Stock)
    fp: int = 0
    rate: float | None = None
    build_hours: float = 0
    unknown: list[TechItem] = field(default_factory=list)
    cycle: bool = False
    member: MemberState | None = None  # None: a new start
    there: Requirements | None = None  # what is met now

    @property
    def done_count(self) -> int:
        return sum(state.done for state in self.goals)

    @property
    def open_goals(self) -> list[GoalState]:
        return [state for state in self.goals if not state.done]

    @property
    def percent(self) -> int:
        """Average of the goals, so that seven of ten mines show as well."""
        return round(sum(state.percent for state in self.goals) / len(self.goals)) if self.goals else 0

    @property
    def step_count(self) -> int:
        return sum(len(state.steps) for state in self.goals)

    @property
    def steps(self) -> list[tuple[GoalState, Step]]:
        return [(state, step) for state in self.goals for step in state.steps]

    @property
    def research_hours(self) -> float | None:
        return self.fp / self.rate if self.fp and self.rate else None

    def research_finish(self, now: datetime) -> datetime | None:
        """None as well when it lies beyond what a date can hold."""
        try:
            return now + timedelta(hours=self.research_hours) if self.research_hours else None
        except OverflowError:
            return None


def _level_costs(item: TechItem, level: int) -> dict[str, int] | None:
    """The costs in the level table, None without a usable row."""
    for row in (item.attributes or {}).get("levels") or []:
        if row.get("Stufe") == level:
            costs = {
                Resource.key_for(column): amount
                for column, amount in row.items()
                if column.strip().lower() in Resource.ALIASES and isinstance(amount, int) and amount > 0
            }
            return costs or None
    return None


def _price(step: Step, first: int | None, catalog: Catalog, factors: dict, slots: int = 1) -> None:
    """Fill in costs, research points and build time of ``step`` with the member's factors.
    ``first``: the first level to build, None without levels. ``slots``: how many ships the yards
    build at the same time; an order of ships uses them all."""
    item, factor = step.item, factors.get(step.item.pk)
    attributes = item.attributes or {}
    base = catalog.costs.get(item.pk, {})
    workers = attributes.get("workers")
    if first is None:
        share = -(-step.count // MAX_PARTS)
        if item.kind == TechItem.Kind.SHIP:
            share = -(-share // slots) * slots
        units = [(base, min(share, step.count - done)) for done in range(0, step.count, share)]
    else:
        step.level_from, step.level_to = first, first + step.count - 1
        rows = [(level, _level_costs(item, level)) for level in range(first, first + step.count)]
        # the plain costs are those of level 1; for a higher level without a row they are unknown
        units = [(row if row is not None else base if level == 1 else {}, 1) for level, row in rows]
        step.unknown = any(row is None and level > 1 for level, row in rows)
    if item.kind == TechItem.Kind.RESEARCH:
        step.fp, hours = item.fp or 0, 0
    else:
        hours = (duration_hours(item.duration) or 0) * (factor.time if factor else 1)
        step.hours = hours * step.count
    costs: Counter = Counter()
    for unit, count in units:
        spend = {
            key: (apply_factor(amount, factor.cost) if factor else amount) * count
            for key, amount in unit.items()
            if key != POPULATION
        }
        if isinstance(workers, int) and workers > 0:
            spend[POPULATION] = workers * count
        costs.update(spend)
        step.parts.append(Part(count, spend, hours * count))
    if item.is_placeholder or (item.fp is None and not costs and not attributes.get("free")):
        step.unknown = True
    order = {key: index for index, key in enumerate(catalog.resources)}
    step.spend = {key: costs[key] for key in sorted(costs, key=lambda k: order.get(k, 999)) if costs[key]}
    step.costs = [(catalog.resources.get(key, key), amount) for key, amount in step.spend.items()]


def _count_goal(state: GoalState, have: Holdings, planned: dict[str, Counter]) -> None:
    """Fill in what is there, under construction and planned before, and what is still missing."""
    goal, item = state.goal, state.goal.item
    pk, place = item.pk, place_key(goal.planet)
    state.place = place
    owned = int(pk in have.owned)
    if item.kind == TechItem.Kind.RESEARCH:
        state.have, state.covered = owned, int(any(c[pk] for c in planned.values()))
        state.running = int(pk == have.researching)
    elif item.kind == TechItem.Kind.SHIP:
        spots = [place] if place else list(have.ships_at)
        state.have = sum(have.ships_at.get(spot, {}).get(pk, 0) for spot in spots)
        state.covered = planned[place][pk] if place else sum(c[pk] for c in planned.values())
    elif place:
        state.have = have.at.get(place, Counter())[pk]
        state.running = have.running.get(place, Counter())[pk]
        state.covered = planned[place][pk]
    elif state.levels and have.at:
        # "Stufe 5" without a planet: the planet that is furthest
        places = set(have.at) | set(have.running) | set(planned)
        best = max(
            sorted(places),
            key=lambda p: (
                have.at.get(p, Counter())[pk] + have.running.get(p, Counter())[pk] + planned.get(p, Counter())[pk]
            ),
        )
        state.place = best
        state.have = have.at.get(best, Counter())[pk]
        state.running = have.running.get(best, Counter())[pk]
        state.covered = planned.get(best, Counter())[pk]
    else:
        state.have = have.counts[pk] or owned
        state.running = have.running_total()[pk]
        state.covered = sum(c[pk] for c in planned.values())
    state.missing = max(goal.amount - state.have - state.running - state.covered, 0)


def _notes(state: GoalState, have: Holdings, from_scratch: bool) -> None:
    goal, item = state.goal, state.goal.item
    attributes = item.attributes or {}
    limit = attributes.get("limit")
    if (
        limit
        and goal.amount > limit
        and not state.levels
        and (goal.planet or attributes.get("limit_scope") == "Spieler")
    ):
        state.notes.append(f"Das Spiel erlaubt höchstens {limit} pro {attributes.get('limit_scope') or 'Planet'}.")
    if from_scratch or state.done or item.kind not in (TechItem.Kind.BUILDING, TechItem.Kind.DEFENSE):
        return
    place = place_key(goal.planet)
    if place and place not in have.at and (have.at or item.pk in have.owned):
        state.notes.append("Bestand auf diesem Planeten unbekannt, mit 0 gerechnet.")
    elif not place and goal.amount > 1 and item.pk in have.owned and not have.counts[item.pk]:
        state.notes.append("Vorhanden, aber die Anzahl ist unbekannt; mit 1 gerechnet.")


def _best_place(item_id: int, there: Requirements, have: Holdings) -> str:
    """For a goal without a planet: the known planet where the fewest requirements are missing."""
    return min(sorted(have.at), key=lambda place: len(there.missing(item_id, place)), default="")


def progress(have: Holdings, goal: PlanGoal) -> GoalState:
    """How far a single goal is, without steps and costs."""
    state = GoalState(goal, levels=has_levels(goal.item))
    _count_goal(state, have, defaultdict(Counter))
    return state


def evaluate(plan: BuildPlan, now: datetime) -> Evaluation:
    goals = list(plan.goals.select_related("item"))
    return evaluate_goals(None if plan.from_scratch else member_state(plan.user, now), goals, Catalog())


def evaluate_goals(member: MemberState | None, goals: list[PlanGoal], catalog: Catalog) -> Evaluation:
    """``member`` None: a new start, with neutral costs and without stock. No queries of its own, so
    it can be asked again with other goals or another order."""
    from_scratch = member is None
    have = Holdings() if from_scratch else member.have
    result = Evaluation(member=member)
    finished = {place: set(+counts) for place, counts in have.at.items()}
    for goal in goals:
        if goal.done_at:  # done by hand counts as there for the other goals as well
            finished.setdefault(place_key(goal.planet), set()).add(goal.item_id)
    by_planet = from_scratch or bool(have.at)
    now_there = result.there = Requirements(catalog, finished, have.owned, by_planet)
    # what is being built needs no step any more, and later goals build on earlier ones
    then_there = Requirements(catalog, finished, have.owned, by_planet)
    for place, counts in have.running.items():
        then_there.add(place, set(counts))
    if have.researching:
        then_there.add("", {have.researching})

    planned: dict[str, Counter] = defaultdict(Counter)
    needed: list[tuple[GoalState, set[int]]] = []
    for goal in goals:
        state = GoalState(goal, levels=has_levels(goal.item))
        _count_goal(state, have, planned)
        _notes(state, have, from_scratch)
        if goal.planet:
            state.planet = member.planet_name(place_key(goal.planet)) if member else goal.planet
        result.goals.append(state)
        if state.done:
            state.missing = 0
        if not state.missing:
            continue
        if not state.place and goal.item.kind != TechItem.Kind.RESEARCH:
            state.place = _best_place(goal.item_id, then_there, have)
        ids = then_there.missing(goal.item_id, state.place)
        if ids and state.place and not goal.planet:
            place = member.planet_name(state.place)
            state.notes.append(f"Voraussetzungen gerechnet für {place}, dort fehlt am wenigsten.")
        planned[state.place].update(ids)
        planned[state.place][goal.item_id] += state.missing
        then_there.add(state.place, ids | {goal.item_id})
        needed.append((state, ids))

    order, result.cycle = catalog.sort({pk for state, ids in needed for pk in ids | {state.goal.item_id}})
    factors = {} if from_scratch else member.factors
    totals: Counter = Counter()
    hidden_at = {} if from_scratch else {planet_place(p): p.buildings_hidden for p in member.planets}
    for state, ids in needed:
        for pk in order:
            if pk in ids:
                step = Step(catalog.items[pk], place=state.place)
                _price(step, 1 if has_levels(step.item) else None, catalog, factors)
                state.steps.append(step)
        step = Step(state.goal.item, count=state.missing, place=state.place, is_goal=True)
        slots = member.yard_slots.get(state.place, 1) if member else 1
        _price(step, state.goal.amount - state.missing + 1 if state.levels else None, catalog, factors, slots)
        state.steps.append(step)
        for step in state.steps:
            step.ready = now_there.met(step.item.pk, state.place) and not step.item.is_placeholder
            totals.update(step.spend)
            result.fp += step.fp
            result.build_hours += step.hours
            if step.unknown and step.item not in result.unknown:
                result.unknown.append(step.item)
        hidden = hidden_at.get(state.place)
        if hidden and any(step.item.kind == TechItem.Kind.BUILDING for step in state.prerequisites):
            state.notes.append(
                f"Auf {member.planet_name(state.place)} fehlen iudb {hidden} Gebäudearten, die im Spiel ausgeblendet "
                "sind. Steht dort schon eine Voraussetzung, kopier die Gebäudeseite mit „Ausgeblendete anzeigen“."
            )

    if not from_scratch:
        result.stock, result.rate = member.stock, member.rate
    known = result.stock.planets > 0
    for key, name in catalog.resources.items():
        if totals[key]:
            have_now = result.stock.amounts.get(key, 0) if known else None
            result.resources.append(ResourceRow(key, name, totals[key], have_now, result.stock.per_hour.get(key)))
    return result

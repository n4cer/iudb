"""When the steps of a plan can be done: a schedule from now on.

What it knows of the game:

- Research runs one after the other, with the member's research points per hour.
- A planet builds one building after the other: in the build queues seen so far a waiting order starts
  when the one before it ends. The number of build slots only says how many orders may wait.
- Ships are built next to that, as many at a time as the shipyards have slots.
- A step is paid when it starts, and its requirements have to be finished by then.

What it assumes: the stock has grown since the last page (``holdings``), production stays as it is
now and grows by what is under construction and what the plan adds, with the density of the planet
and the member's bonuses (``planning.production``); the resources of all planets count together, so
they are sent where they are needed; what the member does not produce at all is delivered in time.
Transports take time only for the next orders of each planet (``supply``, ``hold``); for later ones
they can start early enough. What is in the air counts when it lands. It leaves out rising costs,
storages that fill up and the population; ``Hint`` names the last two when they matter.

New steel works turn iron and energy into steel, as much as the member sets; water and VV4A are made
the same way. The schedule is worked out with and without each of these conversions, and the one that
finishes soonest counts. They only take what is produced and not needed for a step planned already.
If a resource would have to be delivered otherwise, making it comes first, unless that takes too long.

The order of the goals is their priority. A later goal may start earlier, but it never takes
resources an earlier one is waiting for.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from itertools import combinations
from math import ceil, inf

from django.utils import timezone

from techtree.models import TechItem
from techtree.ship_queue import ship_queue

from .catalog import POPULATION, Catalog
from .evaluate import Evaluation, GoalState, Part, Step
from .holdings import MemberState, planet_place
from .production import lab_points

RESEARCH, BUILD, YARD = "research", "build", "yard"
FAR = 24 * 365 * 5  # hours; what takes longer has no date
OWN_LIMIT = 24 * 365  # hours; a plan that takes longer with own production counts on deliveries instead
TRANSPORT = "transport"  # what a block waits for if not a resource
SOON = 0.05  # hours; what starts within three minutes can be started now


class Account:
    """The stock of one resource over time: it grows with a rate that may change, and is spent."""

    def __init__(self, amount: float, rate: float):
        self.times, self.levels, self.rates, self.changes = [0.0], [float(amount)], [float(rate)], [float(amount)]

    def _level(self, index: int, time: float) -> float:
        """The level at ``time`` within the stretch that starts at ``index``. A negative rate is
        reported as a hint, but does not eat up what is reserved."""
        return self.levels[index] + max(self.rates[index], 0) * (time - self.times[index])

    def _point(self, time: float) -> int:
        """The index of the point at ``time``, which is added if there is none."""
        index = bisect_right(self.times, time) - 1
        if self.times[index] < time:
            level = self._level(index, time)
            index += 1
            self.times.insert(index, time)
            self.levels.insert(index, level)
            self.rates.insert(index, self.rates[index - 1])
            self.changes.insert(index, 0.0)
        return index

    def _settle(self, index: int) -> None:
        for i in range(index, len(self.times)):
            before = self._level(i - 1, self.times[i]) if i else 0
            self.levels[i] = before + self.changes[i]

    def change(self, amount: float, time: float) -> None:
        """Add to the stock (or take from it) at ``time``."""
        index = self._point(time)
        self.changes[index] += amount
        self._settle(index)

    def speed_up(self, rate: float, time: float) -> None:
        index = self._point(time)
        self.rates[index:] = [value + rate for value in self.rates[index:]]
        self._settle(index)

    def earliest(self, amount: float, ready: float) -> float:
        """The first time from ``ready`` on at which ``amount`` can be spent without lacking it for
        something planned later; ``inf`` if there will never be enough."""
        short = next((i for i in reversed(range(len(self.times))) if self.levels[i] < amount - 1e-6), None)
        if short is None:
            return ready
        rate = self.rates[short]
        time = self.times[short] + (amount - self.levels[short]) / rate if rate > 0 else inf
        if short + 1 < len(self.times):
            time = min(time, self.times[short + 1])
        return max(ready, time)

    def spare(self, time: float) -> float:
        """How much per hour can be taken from ``time`` on for good, without lacking it for
        something planned later."""
        index = bisect_right(self.times, time) - 1
        rates = self.rates[index:]
        reserves = (
            level / (when - time) for when, level in zip(self.times[index + 1 :], self.levels[index + 1 :], strict=True)
        )
        return max(min([*rates, *reserves]), 0)

    def shortage(self, amount: float, time: float) -> float:
        """How much is lacking to spend ``amount`` at ``time``."""
        index = bisect_right(self.times, time) - 1
        return max(amount - min([self._level(index, time), *self.levels[index + 1 :]]), 0)


class Pace:
    """Research points per hour over time."""

    def __init__(self, rate: float):
        self.steps = [(0.0, rate)]

    def speed_up(self, rate: float, time: float) -> None:
        self.steps = sorted([*self.steps, (time, rate)])

    def end(self, start: float, points: float) -> float:
        """When a research with ``points`` that starts at ``start`` is done."""
        rate, time = 0.0, start
        for index, (since, added) in enumerate(self.steps):
            rate += added
            until = self.steps[index + 1][0] if index + 1 < len(self.steps) else inf
            if until <= time:
                continue
            time = max(time, since)
            if rate > 0 and time + points / rate <= until:
                return time + points / rate
            if until < inf:
                points -= max(rate, 0) * (until - time)
                time = until
        return inf if points > 0 else time


@dataclass(eq=False)
class Block:
    """One part of a step on its lane, in hours from now."""

    state: GoalState
    step: Step
    part: Part
    ready: float = 0  # its lane is free and the requirements are finished
    start: float = inf
    end: float = inf
    waits_for: str = ""  # key of the resource that comes last, if that is after ``ready``
    after: Block | None = None  # what had to be finished before ``ready``; None: running orders or nothing
    needs: bool = False  # ``after`` is a requirement, not only the block before it on the lane
    behind_research: bool = False  # ``ready`` is the end of the running research
    queue_now: bool = False  # could be ordered now: requirements and resources are there, a build slot is free


@dataclass(eq=False)
class Run:
    """A step of the plan from the start of its first part to the end of its last one."""

    lane: Lane
    state: GoalState
    step: Step
    blocks: list[Block]
    now: datetime
    names: dict[str, str]  # resource key -> name

    @property
    def start(self) -> float:
        return self.blocks[0].start

    @property
    def end(self) -> float:
        return self.blocks[-1].end

    @property
    def starts_now(self) -> bool:
        return self.start <= SOON

    @property
    def start_at(self) -> datetime | None:
        return at(self.now, self.start)

    @property
    def end_at(self) -> datetime | None:
        return at(self.now, self.end)

    @property
    def day(self) -> date | None:
        """The day it starts, to group the steps by."""
        return timezone.localdate(self.start_at) if self.start_at else None

    @property
    def queue_now(self) -> bool:
        return self.blocks[0].queue_now and not self.starts_now

    @property
    def waits_for(self) -> str:
        return self.blocks[0].waits_for

    @property
    def first_costs(self) -> list[tuple[str, int]]:
        """What the first order costs: (resource name, amount)."""
        return [(self.names.get(key, key), amount) for key, amount in self.blocks[0].part.spend.items()]

    @property
    def reason(self) -> str:
        """What has to happen before the first part can start, "" if it can start now."""
        block = self.blocks[0]
        if self.starts_now:
            return ""
        if block.waits_for == TRANSPORT:
            return "wenn der Transport da ist"
        if block.waits_for:
            return f"wenn genug {self.names.get(block.waits_for, block.waits_for)} da ist"
        if block.after is None:
            return "nach der laufenden Forschung" if block.behind_research else "nach dem laufenden Auftrag"
        before, research = block.after.step, TechItem.Kind.RESEARCH
        # a ship and the research for it often have the same name
        kind = "der Forschung " if before.item.kind == research and self.step.item.kind != research else ""
        return f"nach {kind}{before.title}"

    @property
    def hours(self) -> float | None:
        """Pure building or research time."""
        total = sum(block.end - block.start for block in self.blocks)
        return total if total < inf else None


@dataclass(eq=False)
class Lane:
    """What runs one after the other: research, the buildings or the ships of a planet."""

    kind: str
    place: str = ""
    label: str = ""
    taken: list[tuple[float, float, Block | None]] = field(default_factory=list)  # None: a running order
    busy: list[tuple[str, float, float]] = field(default_factory=list)  # running orders: (name, start, end)
    slots: int = 0  # how many more orders fit into the build queue now
    runs: list[Run] = field(default_factory=list)

    def fit(self, time: float, duration) -> tuple[float, bool, Block | None]:
        """The first time from ``time`` on at which the lane has room for ``duration(start)`` hours:
        (time, whether it had to move, the block it comes after)."""
        moved, after = False, None
        for start, end, block in self.taken:
            if end <= time or time + duration(time) <= start:
                continue
            time, moved, after = end, True, block
        return time, moved, after

    def take(self, block: Block | None, start: float, end: float) -> None:
        self.taken.append((start, end, block))
        self.taken.sort(key=lambda entry: entry[:2])


@dataclass
class Hint:
    icon: str
    text: str


# (place, item id) and item id alone -> [(time, count, the block that brings it; None: a running order)]
Arrivals = dict[tuple[str, int] | int, list[tuple[float, int, Block | None]]]


# (id of the step, number of its part) -> hours from now at which its resources are on the planet
Held = dict[tuple[int, int], float]


@dataclass
class Forecast:
    now: datetime
    goals: list[GoalState] = field(default_factory=list)
    arrivals: Arrivals = field(default_factory=dict)
    lanes: list[Lane] = field(default_factory=list)
    ends: list[float] = field(default_factory=list)  # by goal, in hours from now; inf: not known
    deliveries: dict[str, int] = field(default_factory=dict)  # resource key -> amount from others
    last: list[Block | None] = field(default_factory=list)  # by goal: the block that finishes it
    hints: list[Hint] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    with_stock: bool = False  # waiting for resources is included
    convert: set[str] = field(default_factory=set)  # the new conversions that run

    @property
    def runs(self) -> list[Run]:
        """All steps with a start, soonest first."""
        found = [run for lane in self.lanes for run in lane.runs if run.start < FAR]
        return sorted(found, key=lambda run: (run.start, run.end))

    @property
    def delivered(self) -> list[tuple[str, int]]:
        """What is assumed to come from others: (resource name, amount)."""
        return [(self.names.get(key, key), amount) for key, amount in self.deliveries.items()]

    def replaces(self, other: Forecast, key: str) -> bool:
        """Own production takes the place of what others deliver in ``other``. A little may still come
        from them, e.g. for the building that makes it."""
        return 10 * self.deliveries.get(key, 0) <= other.deliveries.get(key, 0) > 0

    @property
    def current(self) -> list[Run]:
        """What the member can order right now."""
        return [run for run in self.runs if run.starts_now or run.queue_now]

    @property
    def coming(self) -> list[Run]:
        """The next step of every lane on which nothing can be ordered now, soonest first."""
        busy = {id(run.lane) for run in self.current}
        found: dict[int, Run] = {}
        for run in self.runs:
            if id(run.lane) not in busy:
                found.setdefault(id(run.lane), run)
        return list(found.values())

    def when(self, state: GoalState) -> tuple[float, Block | None]:
        """When a goal has its amount, with what is under construction and what the plan brings, and
        the block that completes it; ``inf`` if that is not enough. Also for goals that are not in
        the plan."""
        if state.done:
            return 0, None
        if state.goal.planet or state.levels:
            keys = [(state.place, state.goal.item_id)]
        else:
            keys = [state.goal.item_id]
        have = state.have
        for key in keys:
            for time, count, block in sorted(self.arrivals.get(key, ()), key=lambda entry: entry[0]):
                have += count
                if have >= state.goal.amount:
                    return time, block
        return inf, None

    @property
    def end(self) -> float:
        """When the last goal is reached that can be dated."""
        return max((end for end in self.ends if end < FAR), default=0)

    @property
    def complete(self) -> bool:
        """Every goal has a date."""
        return all(end < FAR for end in self.ends)

    @property
    def finish(self) -> datetime | None:
        """When everything is done; None if that is not known."""
        return at(self.now, max(self.ends, default=0)) if self.complete else None

    def finish_of(self, index: int) -> datetime | None:
        return at(self.now, self.ends[index])

    def _spent(self, index: int | None) -> Counter:
        """Hours by what they go into, until a goal (or the last one) is done: "research", "build",
        "busy", or the key of a resource. Followed back from its end: what each step waited for, and
        what that waited for."""
        spent: Counter = Counter()
        if index is None:
            index = max(range(len(self.ends)), key=lambda i: (self.ends[i] < FAR, self.ends[i]), default=None)
        if index is None or not self.ends[index] < FAR:
            return spent
        block = self.last[index]
        if block is None:
            spent["busy"] = self.ends[index]
        while block is not None:
            kind = RESEARCH if block.step.item.kind == TechItem.Kind.RESEARCH else BUILD
            spent[kind] += block.end - block.start
            if block.waits_for:
                spent[block.waits_for] += block.start - block.ready
            if block.after is None:
                spent["busy"] += block.ready
            block = block.after
        return spent

    def split(self, index: int | None = None) -> list[tuple[str, str, float]]:
        """The same for display: (CSS class, label, hours), longest first."""
        labels = {RESEARCH: "Forschen", BUILD: "Bauen", "busy": "Laufende Aufträge"}
        names = {**self.names, TRANSPORT: "Transporte"}
        return [
            (key if key in labels else "wait", labels.get(key) or f"Warten auf {names.get(key, key)}", hours)
            for key, hours in self._spent(index).most_common()
            if hours > SOON
        ]

    def waits(self) -> list[str]:
        """Keys of the resources the plan waits for, the longest first."""
        work = (RESEARCH, BUILD, "busy", TRANSPORT)
        return [key for key, hours in self._spent(None).most_common() if key not in work and hours > SOON]


def at(now: datetime, hours: float) -> datetime | None:
    return now + timedelta(hours=hours) if hours < FAR else None


def _hours(now: datetime, moment: datetime | None) -> float:
    return max((moment - now).total_seconds() / 3600, 0) if moment else 0


class _Research:
    """The research points of a member by planet, to apply what raises them by a percentage."""

    def __init__(self, member: MemberState, catalog: Catalog, rate: float):
        self.member, self.catalog, self.pace = member, catalog, Pace(rate)
        at = member.stock.research_at
        known = at and abs(sum(at.values()) - rate) < 0.01 * rate
        # (place, from when, points per hour); "" may be on any planet
        self.parts = [(place, 0.0, points) for place, points in at.items()] if known else [("", 0.0, rate)]
        self.reported = len(self.parts)
        self.later: list[tuple[str, float, float]] = []  # the same for bonuses: (place, from when, share)
        self.fresh: set[tuple[int, str]] = set()  # (item, place) of bonuses under construction
        # points without bonuses of all planets, which decide what one more laboratory brings
        self.base = 0.0

    def _share(self, place: str) -> float:
        """What the member has already makes of one point at ``place``."""
        have, factor = self.member.have, self.member.yields.bonus.research
        for pk, (share, everywhere) in self.catalog.research_bonuses.items():
            there = have.owned if everywhere or place not in have.at else +have.at[place]
            if pk in there and (pk, place) not in self.fresh and (pk, "") not in self.fresh:
                factor *= 1 + share
        return factor

    def _add(self, place: str, time: float, points: float) -> None:
        self.parts.append((place, time, points))
        self.pace.speed_up(points, time)

    def _raise(self, parts: list, place: str, time: float, share: float) -> None:
        for where, since, points in parts:
            if not place or not where or where == place:
                self._add(where, max(since, time), points * share)

    def not_yet(self, pk: int, place: str) -> None:
        """The reported points do not have this bonus yet, even if the member counts as its owner."""
        self.fresh.add((pk, "" if self.catalog.research_bonuses[pk][1] else place))

    def measure(self) -> None:
        """Work out ``base`` from the reported points."""
        self.base = sum(points / self._share(place) for place, _, points in self.parts[: self.reported])

    def add_labs(self, item: TechItem, effects, place: str, time: float, count: int) -> None:
        total = 0.0
        for _ in range(count):
            points = lab_points(item, effects, self.base)
            self.base += points
            total += points
        before = len(self.parts)
        self._add(place, time, total * self._share(place))
        for bonus in self.later:
            self._raise(self.parts[before:], *bonus)

    def add_bonus(self, pk: int, place: str, time: float) -> None:
        share, everywhere = self.catalog.research_bonuses[pk]
        bonus = ("" if everywhere else place, time, share)
        self._raise(list(self.parts), *bonus)
        self.later.append(bonus)


class _Scheduler:
    def __init__(self, result: Evaluation, catalog: Catalog, now: datetime, convert=frozenset(), held=None):
        self.result, self.catalog, self.now, self.convert = result, catalog, now, convert
        self.held: Held = held or {}
        # what new conversions make and use up per hour, by resource key
        self.made: Counter = Counter()
        self.used: Counter = Counter()
        self.member: MemberState = result.member
        stock = result.stock
        self.accounts = (
            {
                key: Account(stock.amounts.get(key, 0), stock.per_hour.get(key, 0))
                for key in catalog.resources
                if key != POPULATION
            }
            if stock.planets
            else {}
        )
        for hours, load in (entry for landed in self.member.traffic.cargo.values() for entry in landed):
            for key, amount in load.items():
                if key in self.accounts:
                    self.accounts[key].change(amount, hours)
        self.research = _Research(self.member, catalog, result.rate) if result.rate else None
        self.lanes: dict[tuple[str, str], Lane] = {}
        self.done: Arrivals = defaultdict(list)
        self.deliveries: Counter = Counter()
        self.research_end: float | None = None  # of the running research
        self.coming: Counter = Counter()  # production per hour of what is under construction
        self._running()

    def _finished(self, place: str, item_id: int, time: float, count: int, block: Block | None) -> None:
        for key in ((place, item_id), item_id):
            self.done[key].append((time, count, block))

    def _running(self) -> None:
        """What the member builds already."""
        brings = []  # (item, place, when) of what the reported production does not have yet
        seen = self.result.stock.seen
        for planet in self.member.planets:
            place = planet_place(planet)
            lane, before = self.lane(BUILD, place), 0.0
            for entry in planet.constructions.all():  # sorted by their end
                end = _hours(self.now, entry.completes_at)
                item = self.catalog.items.get(entry.item_id)
                if (
                    item
                    and entry.completes_at
                    and (end > 0 or entry.completes_at > seen.get(place, entry.completes_at))
                ):
                    brings.append((item, place, max(end, 0)))
                if end <= 0:
                    continue
                lane.busy.append((entry.name, before, end))
                lane.take(None, before, end)
                before = end
                if entry.item_id:
                    self._finished(place, entry.item_id, end, 1, None)
            lane.slots = max((planet.slots or 0) - len(lane.busy), 0)
            ends = [order.ends_at for order in ship_queue(planet.queue_ships, self.now) if order.ends_at]
            if ends:
                yard, end = self.lane(YARD, place), _hours(self.now, max(ends))
                yard.busy.append(("Schiffe im Bau", 0, end))
                yard.take(None, 0, end)
        self._add_running(brings)
        research = self.member.research
        if research is not None:
            ends_at = research.ends_at(self.member.rate)
            end = _hours(self.now, ends_at) if ends_at else inf
            if self.research and self.member.rate and end < FAR:
                # laboratories that are finished meanwhile make it faster
                end = self.research.pace.end(0, end * self.member.rate)
            self.research_end = end
            if self.research and research.item_id in self.catalog.research_bonuses and end < FAR:
                self.research.add_bonus(research.item_id, "", end)
            self._finished("", research.item_id, end, 1, None)
            if end < FAR:
                lane = self.lane(RESEARCH, "")
                lane.busy.append((research.item.name, 0, end))
                lane.take(None, 0, end)

    def _add_running(self, brings: list[tuple[TechItem, str, float]]) -> None:
        """What the reported production does not have yet, soonest first."""
        if self.research:
            for item, place, _ in brings:
                if item.pk in self.catalog.research_bonuses:
                    self.research.not_yet(item.pk, place)
            self.research.measure()
        for item, place, end in sorted(brings, key=lambda entry: entry[2]):
            self._bring(item, place, end, 1)
            self.coming.update(self.member.yields.per_hour(item, self.catalog.effects(item), place))

    def lane(self, kind: str, place: str) -> Lane:
        place = "" if kind == RESEARCH else place
        if (kind, place) not in self.lanes:
            label = "Forschung" if kind == RESEARCH else self.member.planet_name(place) or "Planet egal"
            self.lanes[kind, place] = Lane(kind, place, label)
        return self.lanes[kind, place]

    def _requirements(self, step: Step) -> tuple[float, Block | None]:
        """When the last open requirement of a step is finished, and with which block. One of several
        is enough."""
        there = self.result.there
        latest: tuple[float, Block | None] = (0, None)
        for required in there.open(step.item.pk, step.place):
            times = []
            for option in self.catalog.options(step.item.pk, required):
                anywhere = step.item.pk in self.catalog.research or there.counts_everywhere(option)
                keys = [option] if anywhere or not step.place else [(step.place, option), ("", option)]
                times += [(time, block) for key in keys for time, _, block in self.done.get(key, ())]
            if times:
                latest = max(latest, min(times, key=lambda entry: entry[0]), key=lambda entry: entry[0])
        return latest

    def _duration(self, step: Step, part: Part, start: float) -> float:
        if step.item.kind == TechItem.Kind.RESEARCH:
            if not step.fp:
                return 0
            return self.research.pace.end(start, step.fp) - start if self.research else inf
        if step.item.kind == TechItem.Kind.SHIP:
            slots = self.member.yard_slots.get(step.place, 1)
            return part.hours / part.count * ceil(part.count / slots)
        return part.hours

    def _payable(self, spend: dict[str, int], time: float) -> tuple[float, str]:
        """The first time from ``time`` on at which all resources are there, and the one that comes last."""
        latest, last = time, ""
        for key, amount in spend.items():
            when = self.accounts[key].earliest(amount, time)
            if latest < when < inf:
                latest, last = when, key
        return latest, last

    def _pay(self, spend: dict[str, int], time: float) -> None:
        for key, amount in spend.items():
            account = self.accounts[key]
            if account.earliest(amount, time) == inf:  # not produced at all: assumed to be delivered
                missing = account.shortage(amount, time)
                account.change(missing, time)
                self.deliveries[key] += missing
            account.change(-amount, time)

    def _schedule(self, lane: Lane, block: Block, needed: float, requirement: Block | None, held: float) -> None:
        """Find the first time at which lane, requirements and resources allow the block to start, not
        before ``held``."""
        step, part = block.step, block.part
        block.ready, block.after, block.needs = needed, requirement, requirement is not None
        if needed == inf or self._duration(step, part, needed) == inf:
            return
        spend = {key: amount for key, amount in part.spend.items() if key in self.accounts and amount > 0}
        block.queue_now = lane.slots > 0 and needed == held == 0 and self._payable(spend, 0)[0] <= SOON
        time = needed
        while True:
            time, moved, after = lane.fit(time, lambda start: self._duration(step, part, start))
            if moved:
                block.ready, block.after, block.needs, block.waits_for = time, after, False, ""
            paid, key = self._payable(spend, max(time, held))
            if paid <= time:
                break
            time, block.waits_for = paid, key or TRANSPORT
        block.behind_research = block.after is None and block.ready == self.research_end
        block.start, block.end = time, time + self._duration(step, part, time)
        self._pay(spend, time)
        lane.take(block, block.start, block.end)
        if lane.slots and (block.queue_now or block.start <= SOON):
            lane.slots -= 1

    def _bring(self, item: TechItem, place: str, end: float, count: int) -> None:
        """What a finished building adds to production and research."""
        effects, yields = self.catalog.effects(item), self.member.yields
        for key, amount in yields.per_hour(item, effects, place).items():
            if key in self.accounts:
                self.accounts[key].speed_up(amount * count, end)
        if effects.research and self.research:
            self.research.add_labs(item, effects, place, end, count)
        if effects.research_bonus and self.research:
            self.research.add_bonus(item.pk, place, end)
        if effects.converts_to in self.convert:
            self._convert({key: amount * count for key, amount in yields.conversion(effects).items()}, end)

    def _convert(self, conversion: dict[str, float], ready: float) -> None:
        """Run a new conversion at full load as soon as there is enough to spare, otherwise at the
        highest load that is possible for good."""
        used = {key: -amount for key, amount in conversion.items() if amount < 0}
        if not all(key in self.accounts for key in conversion):
            return
        starts = {ready} | {time for key in used for time in self.accounts[key].times if time > ready}
        load, start = 0.0, ready
        for time in sorted(starts):
            possible = min(1, *(self.accounts[key].spare(time) / amount for key, amount in used.items()))
            if possible > load:
                load, start = possible, time
            if load == 1:
                break
        if load:
            for key, amount in conversion.items():
                self.accounts[key].speed_up(amount * load, start)
                (self.made if amount > 0 else self.used)[key] += abs(amount) * load

    def place(self, state: GoalState, step: Step) -> None:
        """Put the parts of a step on their lane."""
        kind = {TechItem.Kind.RESEARCH: RESEARCH, TechItem.Kind.SHIP: YARD}.get(step.item.kind, BUILD)
        lane = self.lane(kind, step.place)
        needed, requirement = self._requirements(step)
        blocks = [Block(state, step, part) for part in step.parts]
        for index, block in enumerate(blocks):
            self._schedule(lane, block, needed, requirement, self.held.get((id(step), index), 0))
            if block.end < inf:
                self._bring(block.step.item, block.step.place, block.end, block.part.count)
            self._finished(step.place, step.item.pk, block.end, block.part.count, block)
        lane.runs.append(Run(lane, state, step, blocks, self.now, self.catalog.resources))

    def run(self) -> Forecast:
        forecast = Forecast(self.now, self.result.goals, self.done)
        forecast.names, forecast.with_stock = self.catalog.resources, bool(self.accounts)
        forecast.convert = self.convert
        for state in self.result.goals:
            for step in state.steps:
                self.place(state, step)
            time, block = forecast.when(state)
            forecast.ends.append(time)
            forecast.last.append(block)
        order = {RESEARCH: 0, BUILD: 1, YARD: 2}
        used = [lane for lane in self.lanes.values() if lane.runs or lane.busy]
        forecast.lanes = sorted(used, key=lambda lane: (lane.kind != RESEARCH, lane.place, order[lane.kind]))
        forecast.deliveries = {key: ceil(amount) for key, amount in self.deliveries.items() if amount >= 1}
        forecast.hints = self._hints()
        return forecast

    def _hints(self) -> list[Hint]:
        """What the schedule leaves out, but the member should think of."""
        added, housing, room = Counter(), 0.0, defaultdict(Counter)
        costs: dict[str, tuple[int, Step]] = {}
        for _, step in self.result.steps:
            effects = self.catalog.effects(step.item)
            housing += effects.housing * step.count
            for key, amount in self.member.yields.per_hour(step.item, effects, step.place).items():
                added[key] += amount * step.count
            for key, amount in effects.storage.items():
                room[key][step.place] += amount * step.count
            for part in step.parts:
                single = {key: amount / part.count for key, amount in part.spend.items()}
                for key, amount in single.items():
                    if key not in costs or amount > costs[key][0]:
                        costs[key] = (amount, step)
        hints = []
        if self.made:
            names = self.catalog.resources
            made = ", ".join(f"+{_de(amount)} {names.get(key, key)}" for key, amount in self.made.items())
            used = ", ".join(f"−{_de(amount)} {names.get(key, key)}" for key, amount in self.used.items())
            text = f"Neue Umwandlung ist mit {made} pro Stunde eingerechnet ({used}). Stell sie im Spiel so ein."
            hints.append(Hint("info", text))
        stock, names = self.result.stock, self.catalog.resources
        for key, amount in added.items():
            before = stock.per_hour[key] + self.coming[key] if key in stock.per_hour else None
            if before is not None and amount < 0 and before + amount < 0:
                hints.append(
                    Hint(
                        "warning",
                        f"{names.get(key, key)}: Danach verbrauchst du {_de(-before - amount)} pro Stunde mehr, "
                        "als du herstellst.",
                    )
                )
        for key, (amount, step) in costs.items():
            rooms = [stock.storage[step.place]] if step.place in stock.storage else list(stock.storage.values())
            known = [place[key] + sum(room[key].values()) for place in rooms if key in place]
            if known and amount > max(known):
                hints.append(
                    Hint(
                        "box",
                        f"{step.item.name} kostet {_de(amount)} {names.get(key, key)}, in dein Lager passen "
                        f"{_de(max(known))}. Bau vorher das Lager aus.",
                    )
                )
        need = next((row for row in self.result.resources if row.key == POPULATION), None)
        if need is not None and need.missing and need.missing > housing:
            hints.append(
                Hint("people", f"Es fehlen {_de(need.missing - housing)} freie Einwohner. Plane Wohnhäuser ein.")
            )
        return hints


def _de(value: float) -> str:
    return f"{ceil(value):,}".replace(",", ".")


def forecast(result: Evaluation, catalog: Catalog, now: datetime) -> Forecast | None:
    """None for a new start: without a member there is neither a stock nor a queue to start from."""
    if result.member is None:
        return None
    running = (catalog.items.get(c.item_id) for p in result.member.planets for c in p.constructions.all())
    added = [*(step.item for _, step in result.steps), *(item for item in running if item)]
    kinds = sorted({kind for item in added if (kind := catalog.effects(item).converts_to)})
    plain = _Scheduler(result, catalog, now).run()
    # every combination, because one conversion may help while another one takes what is needed
    choices = [set(chosen) for count in range(1, len(kinds) + 1) for chosen in combinations(kinds, count)]
    tried = [_Scheduler(result, catalog, now, chosen).run() for chosen in choices]
    # what a conversion uses up completely would count as delivered by others, and the plan look faster
    fair = [f for f in tried if all(n <= plain.deliveries.get(key, 0) for key, n in f.deliveries.items())]
    # who plans a rolling mill wants to make VV4A, even if having it delivered in time would be faster
    own = [f for f in fair if f.complete and f.end <= OWN_LIMIT and any(f.replaces(plain, kind) for kind in kinds)]
    return min(own or [plain, *fair], key=_lateness)


def research_base(member: MemberState, catalog: Catalog) -> float:
    """The research points of a member without bonuses, as far as the newest pages tell."""
    if not member.rate:
        return 0
    research = _Research(member, catalog, member.rate)
    research.measure()
    return research.base


def hold(forecast: Forecast, result: Evaluation, catalog: Catalog, held: Held) -> Forecast:
    """The same schedule, but some blocks have to wait until a transport is there."""
    return _Scheduler(result, catalog, forecast.now, forecast.convert, held).run()


def _lateness(forecast: Forecast) -> tuple[int, float, float]:
    """The smaller, the better: goals without a date, the last date, and all dates together."""
    dated = [end for end in forecast.ends if end < FAR]
    return len(forecast.ends) - len(dated), round(max(dated, default=0), 3), round(sum(dated), 3)

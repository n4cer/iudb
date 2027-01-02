"""What would make a plan finish sooner, found by trying it out.

Every suggestion is worked out like the plan itself, with one thing changed: a goal moved to the
front, some more buildings that bring what the plan waits for, or everything missing delivered. Both
sides leave out how long transports take. What
the member does not produce at all counts as delivered in time; for that, buildings to make it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from core.templatetags.iudb import de_number, hours_text
from techtree.models import TechItem

from .catalog import POPULATION, Catalog, has_levels
from .forecast import FAR, RESEARCH, Forecast, research_base
from .holdings import MemberState, Stock
from .models import PlanGoal
from .outlook import Outlook, compare
from .production import lab_points

MIN_HOURS, MIN_SHARE = 3, 0.03  # what is worth mentioning
MORE = (3, 10)  # how many more buildings are tried
MAX_BUILDINGS, MAX_PLACES = 3, 4
MAX_ADVICE = 3
MAX_OWN = 2  # resources to make instead of having them delivered


@dataclass
class Advice:
    kind: str  # "move", "add", "order" or "make"
    text: str
    saves: float  # hours
    goal: PlanGoal | None = None  # the goal to move, or a new one (not stored) to put first
    note: str = ""  # what it brings, if that is not the time it saves


def _end(forecast: Forecast) -> float:
    return forecast.end if forecast.complete else FAR


def _producers(member: MemberState, catalog: Catalog, key: str) -> list[TechItem]:
    """Buildings that bring research points or a resource, most for their costs first."""
    found, base = [], research_base(member, catalog) if key == RESEARCH else 0
    for item in catalog.items.values():
        if item.kind != TechItem.Kind.BUILDING or item.is_placeholder or has_levels(item):
            continue
        effects = catalog.effects(item)
        if key == RESEARCH:
            gain = lab_points(item, effects, base)
        else:
            gain = effects.per_hour.get(key, 0) + effects.conversion.get(key, 0)
        if gain > 0:
            price = sum(amount for name, amount in catalog.costs.get(item.pk, {}).items() if name != POPULATION)
            found.append((-gain / (price or 1), item.name, item))
    return [item for _, _, item in sorted(found, key=lambda entry: entry[:2])]


def _more(member: MemberState, there, catalog: Catalog, key: str, later: bool = False) -> list[tuple[int, PlanGoal]]:
    """New goals for buildings the member could order now, with a few more of each. ``later``: also
    those that need something else first, which the plan then adds."""
    result, used = [], 0
    for item in _producers(member, catalog, key):
        places = sorted(member.have.at) or [""]
        places = [place for place in places if there.met(item.pk, place)]
        # first where it brings the most, which differs with the density of the planet
        gains = {p: member.yields.per_hour(item, catalog.effects(item), p).get(key, 0) for p in places}
        places = sorted(places, key=lambda place: -gains[place])[:MAX_PLACES]
        if not places and later:
            places = [""]
        if not places:
            continue
        limit = (item.attributes or {}).get("limit")
        for place in places:
            if place:
                have = member.have.at[place][item.pk] + member.have.running.get(place, {}).get(item.pk, 0)
            else:
                have = member.have.counts[item.pk]
            for count in MORE:
                if not limit or have + count <= limit:
                    result.append((count, PlanGoal(item=item, amount=have + count, planet=place)))
        used += 1
        if used == MAX_BUILDINGS:
            break
    return result


def _make(outlook: Outlook, goals: list[PlanGoal], catalog: Catalog, now: datetime, warnings: int) -> list[Advice]:
    """Buildings to make what the plan otherwise counts on others for."""
    before, member = outlook.pooled, outlook.result.member
    longest = max(2 * before.end, before.end + 14 * 24)
    found = []
    for key, amount in sorted(before.deliveries.items(), key=lambda entry: -entry[1]):
        best = None
        for count, goal in _more(member, outlook.result.there, catalog, key, later=True):
            after = compare([goal, *goals], member, catalog, now)
            others = any(n > before.deliveries.get(name, 0) for name, n in after.deliveries.items())
            if others or not after.complete or after.end > longest or not after.replaces(before, key):
                continue
            if sum(hint.icon == "warning" for hint in after.hints) > warnings:
                continue
            if best is None or after.end < best[0].end:
                best = after, count, goal
        if best is None:
            continue
        after, count, goal = best
        name, left = catalog.resources[key], after.deliveries.get(key, 0)
        place = f" auf {member.planet_name(goal.planet)}" if goal.planet else ""
        still = f"nur noch {de_number(left)} statt {de_number(amount)}" if left else f"die {de_number(amount)}"
        note = (
            f"Dann musst du dir {still} {name} {'' if left else 'nicht '}liefern lassen. "
            f"Der Plan dauert so etwa {hours_text(after.end)}, mit pünktlicher Lieferung {hours_text(before.end)}."
        )
        text = f"Stell {name} selbst her: Bau zuerst {count} × {goal.item.name}{place}"
        found.append(Advice("make", text, before.end - after.end, goal, note))
        if len(found) == MAX_OWN:
            break
    return found


def advice(outlook: Outlook, goals: list[PlanGoal], catalog: Catalog, now: datetime) -> list[Advice]:
    """The best few suggestions; none if the plan has no date to improve."""
    forecast, result = outlook.pooled, outlook.result
    if forecast is None or not result.open_goals or not forecast.complete:
        return []
    member, end = result.member, forecast.end
    warnings = sum(hint.icon == "warning" for hint in forecast.hints)

    def saved(goals: list[PlanGoal], member: MemberState = member) -> float:
        tried = compare(goals, member, catalog, now)
        if sum(hint.icon == "warning" for hint in tried.hints) > warnings:
            return 0  # finishes sooner, but only by spending more than there is
        return end - _end(tried)

    found: list[Advice] = []
    moves = []
    for state in result.open_goals[1:]:
        effects = catalog.effects(state.goal.item)
        gains = [effects.research, effects.research_bonus, *effects.per_hour.values(), *effects.conversion.values()]
        if not any(amount > 0 for amount in gains):
            continue
        others = [goal for goal in goals if goal is not state.goal]
        text = f"Zieh „{state.goal.item.name}“ ganz nach vorn"
        moves.append(Advice("move", text, saved([state.goal, *others]), state.goal))
    found += sorted(moves, key=lambda entry: -entry.saves)[:1]

    split = forecast.split()
    wait = next((key for key in forecast.waits() if key != POPULATION), None)
    slow = [RESEARCH] if split and split[0][0] == RESEARCH else []
    for key in [*([wait] if wait else []), *slow]:
        more = []
        for count, goal in _more(member, result.there, catalog, key):
            place = f" auf {member.planet_name(goal.planet)}" if goal.planet else ""
            text = f"Bau zuerst {count} × {goal.item.name}{place}"
            more.append(Advice("add", text, saved([goal, *goals]), goal))
        found += sorted(more, key=lambda entry: -entry.saves)[:1]

    if wait and any(row.missing for row in result.resources):
        rich = replace(member, stock=Stock(oldest=member.stock.oldest))  # without a stock nothing is waited for
        found.append(Advice("order", "Bestell das Fehlende bei der Allianz", saved(goals, rich)))

    worth = [entry for entry in found if entry.saves >= max(MIN_HOURS, MIN_SHARE * end)]
    best = sorted(worth, key=lambda entry: -entry.saves)[:MAX_ADVICE]
    return best + _make(outlook, goals, catalog, now, warnings)

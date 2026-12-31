"""What would make a plan finish sooner, found by trying it out.

Every suggestion is worked out like the plan itself, with one thing changed: a goal moved to the
front, some more buildings that bring what the plan waits for, or everything missing delivered.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from techtree.models import TechItem

from .catalog import POPULATION, Catalog, has_levels
from .forecast import FAR, RESEARCH
from .holdings import MemberState, Stock
from .models import PlanGoal
from .outlook import Outlook, look

MIN_HOURS, MIN_SHARE = 3, 0.03  # what is worth mentioning
MORE = (3, 10)  # how many more buildings are tried
MAX_BUILDINGS, MAX_PLACES = 3, 4
MAX_ADVICE = 3


@dataclass
class Advice:
    kind: str  # "move", "add" or "order"
    text: str
    saves: float  # hours
    goal: PlanGoal | None = None  # the goal to move, or a new one (not stored) to put first


def _end(outlook: Outlook) -> float:
    return outlook.forecast.end if outlook.forecast.complete else FAR


def _producers(catalog: Catalog, key: str) -> list[TechItem]:
    """Buildings that bring research points or a resource, most for their costs first."""
    found = []
    for item in catalog.items.values():
        if item.kind != TechItem.Kind.BUILDING or item.is_placeholder or has_levels(item):
            continue
        effects = catalog.effects(item)
        gain = effects.research if key == RESEARCH else effects.per_hour.get(key, 0) + effects.conversion.get(key, 0)
        if gain > 0:
            price = sum(amount for name, amount in catalog.costs.get(item.pk, {}).items() if name != POPULATION)
            found.append((-gain / (price or 1), item.name, item))
    return [item for _, _, item in sorted(found, key=lambda entry: entry[:2])]


def _more(member: MemberState, there, catalog: Catalog, key: str) -> list[PlanGoal]:
    """New goals for buildings the member could order now, with a few more of each."""
    result, used = [], 0
    for item in _producers(catalog, key):
        places = sorted(member.have.at) or [""]
        places = [place for place in places if there.met(item.pk, place)][:MAX_PLACES]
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


def advice(outlook: Outlook, goals: list[PlanGoal], catalog: Catalog, now: datetime) -> list[Advice]:
    """The best few suggestions; none if the plan has no date to improve."""
    forecast, result = outlook.forecast, outlook.result
    if forecast is None or not result.open_goals or not forecast.complete:
        return []
    member, end = result.member, forecast.end
    warnings = sum(hint.icon == "warning" for hint in forecast.hints)

    def saved(goals: list[PlanGoal], member: MemberState = member) -> float:
        tried = look(None, goals, member, catalog, now)
        if sum(hint.icon == "warning" for hint in tried.forecast.hints) > warnings:
            return 0  # finishes sooner, but only by spending more than there is
        return end - _end(tried)

    found: list[Advice] = []
    moves = []
    for state in result.open_goals[1:]:
        effects = catalog.effects(state.goal.item)
        gains = [effects.research, *effects.per_hour.values(), *effects.conversion.values()]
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
    return sorted(worth, key=lambda entry: -entry.saves)[:MAX_ADVICE]

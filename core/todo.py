""" "Was steht an?" on the start page: everything that waits for the member, in one list."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.urls import reverse
from django.utils import timezone

from accounts.models import AuditEvent
from core.models import SiteSettings
from fleet import defense, strike
from fleet.incoming import incoming
from planning.forecast import BUILD
from planning.holdings import planet_place
from planning.team import Team, own_open_parts
from techtree.views import queue_state
from universe.refresh import refresh_list

# How long the start page tells a member that an admin acted for them.
ACTED_FOR_DAYS = 7
# A free building slot is only mentioned if the build queue was seen lately.
QUEUE_AGE = timedelta(days=2)
ALARM, SOON = "alarm", "soon"


@dataclass
class Todo:
    icon: str
    text: str
    url: str
    detail: str = ""
    tone: str = ""  # ALARM, SOON or nothing special
    when: datetime | None = None
    before: str = ""  # what stands in front of the time, e.g. "bis"


def _threats(now: datetime) -> list[Todo]:
    return [
        Todo(
            "warning",
            f"Fremde Flotte im Anflug auf {fleet.watch.user.username}",
            reverse("incoming_fleets"),
            fleet.watch.coords,
            ALARM,
            fleet.arrival_at,
            "an",
        )
        for fleet in incoming(now)
        if fleet.suspicious
    ]


def _departure(entry: dict, is_drill: bool, arrival: datetime | None, may_help: bool = True) -> dict:
    """What a member with or without promised ships has to know. ``may_help``: False for guests."""
    if entry["departure"]:
        verb = "müssten" if is_drill else "müssen"
        detail = f"Deine zugesagten Schiffe {verb} spätestens um diese Zeit los."
        return {"detail": detail, "when": entry["departure"], "before": "los"}
    detail = "Du hast Schiffe zugesagt." if entry["pledged"] else "Kannst du Schiffe zusagen?" if may_help else ""
    return {"detail": detail, "when": arrival, "before": "an"}


def _attacks(user) -> list[Todo]:
    result = []
    for entry in defense.alerts(user):
        attack = entry["attack"]
        text = f"Übung: gedachter Angriff auf {attack.coords}" if attack.is_drill else f"Angriff auf {attack.coords}"
        rest = _departure(entry, attack.is_drill, attack.arrival_at, user.can_submit)
        result.append(Todo("shield", text, attack.get_absolute_url(), tone="" if attack.is_drill else ALARM, **rest))
    return result


def _strikes(user, now: datetime) -> list[Todo]:
    result = []
    for entry in strike.alerts(user, now):
        plan = entry["strike"]
        text = f"{'Übung: g' if plan.is_drill else 'G'}emeinsamer Angriff auf {plan.coords}"
        rest = _departure(entry, plan.is_drill, entry["arrival"])
        tone = SOON if entry["departure"] and not plan.is_drill else ""
        result.append(Todo("crosshair", text, plan.get_absolute_url(), tone=tone, **rest))
    return result


def _team_parts(team: Team, user, now: datetime) -> list[Todo]:
    """The member's open parts, one entry per team goal."""
    by_goal: dict[int, list] = {}
    for entry in own_open_parts(team, user):
        by_goal.setdefault(entry.goal.pk, []).append(entry)
    result = []
    for parts in by_goal.values():
        goal = parts[0].goal
        detail = ", ".join(entry.state.goal.title for entry in parts)  # of a shared part only what they promised
        unplanned = sum(not entry.planned for entry in parts)
        if unplanned:
            detail += f" · noch nicht {'' if unplanned == len(parts) else 'alles '}in deinem Plan"
        todo = Todo("flag", f"Teamziel: {goal.title}", goal.get_absolute_url(), detail)
        if goal.due:
            todo.when, todo.before = timezone.make_aware(datetime.combine(goal.due, datetime.max.time())), "bis"
            todo.tone = SOON if goal.due < timezone.localdate(now) else ""
        result.append(todo)
    return result


def _free_slots(team: Team, user, now: datetime) -> list[Todo]:
    """Planets with room in the build queue, and the building the plan has for it."""
    outlook = team.outlooks[user.pk]
    planned: dict[str, str] = {}
    for run in outlook.current:
        if run.lane.kind == BUILD:
            planned.setdefault(run.lane.place, run.step.title)
    result = []
    for planet in team.states[user.pk].planets:
        if not planet.queue_seen_at or now - planet.queue_seen_at > QUEUE_AGE:
            continue
        free = queue_state(planet, now)["free"]
        if free:
            slots = "1 freier Bauplatz" if free == 1 else f"{free} freie Bauplätze"
            title = planned.get(planet_place(planet))
            detail = f"Laut Plan jetzt dran: {title}" if title else "In deinem Plan steht dafür nichts."
            url = outlook.plan.get_absolute_url() if outlook.plan else reverse("plan_list")
            result.append(Todo("building", f"{planet.name}: {slots}", url, detail))
    return result


def acted_for(user, now: datetime) -> list[Todo]:
    """When admins acted for the member in the last days, for the member's own eyes."""
    since = now - timedelta(days=ACTED_FOR_DAYS)
    events = AuditEvent.objects.filter(user=user, action="acting.started", created_at__gte=since)
    return [
        Todo(
            "user",
            f"{event.acting_admin or 'Ein Admin'} hat am {timezone.localtime(event.created_at):%d.%m. um %H:%M} Uhr "
            "in iudb für dich gehandelt",
            reverse("paste_list"),
        )
        for event in events.select_related("acting_admin")[:5]
    ]


def todos(user, now: datetime, team: Team | None) -> list[Todo]:
    """Warnings first, then by time. ``team``: the member with their plan, None for guests."""
    found = []
    if user.can_see_economy:
        found += _threats(now) + _attacks(user)
    if team is not None:
        found += _strikes(user, now) + _team_parts(team, user, now) + _free_slots(team, user, now)
        stale = len(refresh_list(user, SiteSettings.load().scan_fresh_days).systems)
        if stale:
            systems = "1 System" if stale == 1 else f"{stale} Systeme"
            text = f"{systems} in deiner Sichtweite auffrischen"
            found.append(Todo("radar", text, reverse("system_refresh"), "Der Stand in iudb ist alt."))
    never = datetime.max.replace(tzinfo=now.tzinfo)
    return sorted(found, key=lambda todo: (todo.tone != ALARM, todo.tone != SOON, todo.when or never))

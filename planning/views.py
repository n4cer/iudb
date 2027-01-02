from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.permissions import manager_required, submit_required
from logistics.models import Order
from techtree.models import TechItem
from techtree.views import group_items

from .advice import advice
from .catalog import Catalog, has_levels
from .changes import (
    MAX_GOALS,
    PlanningError,
    delete_goal,
    delete_milestone,
    move_goal,
    move_milestone,
    new_milestone,
    put_on_active_plan,
    sort_goals,
)
from .evaluate import GoalState, Step
from .forecast import Run
from .forms import GoalForm, MilestoneForm, NewGoalForm, PlanForm
from .helpers import add_helpers
from .holdings import Holdings, MemberState
from .milestones import MilestoneState, milestone_states
from .models import BuildPlan, Milestone, PlanGoal, TeamGoal
from .optimize import optimize_plan
from .orders import order_url
from .outlook import Outlook, look, with_goals
from .team import Team, own_open_parts, team_members
from .timeline import timeline

MAX_PLANS = 20


def _own_plan(request, pk) -> BuildPlan:
    """Only the owner changes a plan; HC and up may look at it."""
    plan = get_object_or_404(BuildPlan, pk=pk)
    if plan.user_id != request.user.pk:
        raise PermissionDenied("Nur das Mitglied selbst kann seinen Ausbauplan ändern.")
    return plan


def _own_goal(request, pk) -> PlanGoal:
    goal = get_object_or_404(PlanGoal.objects.select_related("plan", "item"), pk=pk)
    _own_plan(request, goal.plan_id)
    return goal


def _to_goals(plan: BuildPlan):
    return redirect(plan.get_absolute_url() + "#ziele")


def _room_for_a_plan(request) -> bool:
    if BuildPlan.objects.filter(user=request.user).count() < MAX_PLANS:
        return True
    messages.error(request, f"Mehr als {MAX_PLANS} Pläne gehen nicht. Lösche zuerst einen alten.")
    return False


def _error_messages(request, form) -> None:
    for errors in form.errors.values():
        for error in errors:
            messages.error(request, error)


def target_groups(catalog: Catalog, have: Holdings | None = None) -> list[dict]:
    """What a goal can be, grouped for a select, with what the member has of each."""
    items = [item for item in catalog.items.values() if not item.is_placeholder]
    for item in items:
        item.has_levels = has_levels(item)
        if have is None:
            item.have = 0
        elif item.has_levels:
            item.have = max((counts[item.pk] for counts in have.at.values()), default=0)
        elif item.kind == TechItem.Kind.SHIP:
            item.have = sum(counts[item.pk] for counts in have.ships_at.values())
        else:
            item.have = have.counts[item.pk] or int(item.pk in have.owned)
    return group_items(sorted(items, key=lambda i: (i.kind, i.category, i.name.casefold())), set())


# --- The member's own plans -------------------------------------------------------------------------


@submit_required
def plan_list(request):
    """ "Meine Planung": the active plan with what is next, the member's part of the team goals and
    their other plans. ``?ziel=<slug>`` (with ``anzahl``) offers to put something on one of the plans."""
    target = TechItem.objects.filter(slug=request.GET.get("ziel", ""), is_placeholder=False).first()
    query = ""
    if target:
        amount = {"anzahl": request.GET["anzahl"]} if request.GET.get("anzahl", "").isdecimal() else {}
        query = f"?{urlencode({'ziel': target.slug} | amount)}"
    form = PlanForm(request.POST or None)
    if request.method == "POST" and _room_for_a_plan(request) and form.is_valid():
        plan = form.save(commit=False)
        plan.user = request.user
        plan.save()
        BuildPlan.objects.activate_newest(request.user)  # the first plan is the active one
        return redirect(plan.get_absolute_url() + query)

    now = timezone.now()
    team = Team([request.user], now)
    member = team.states[request.user.pk]
    active, others = None, []
    for plan in with_goals(BuildPlan.objects.filter(user=request.user)):
        state = None if plan.from_scratch else member
        outlook = look(plan, list(plan.goals.all()), state, team.catalog, now)
        if plan.is_active and active is None:
            active = outlook
        else:
            others.append(outlook)
    templates = BuildPlan.objects.filter(is_template=True, user__is_active=True).exclude(user=request.user)
    context = {
        "form": form,
        "active": active,
        "others": others,
        "templates": with_goals(templates.select_related("user")),
        "parts": own_open_parts(team, request.user),
        "target": target,
        "query": query,
        "target_groups": target_groups(team.catalog, member.have),
        "planets": member.planets,
    }
    return render(request, "planning/plan_list.html", context)


@dataclass
class GoalRow:
    """A goal as the plan page shows it."""

    number: int
    state: GoalState
    finish: datetime | None = None
    split: list = field(default_factory=list)  # what the time until then goes into
    steps: list[tuple[Step, Run | None]] = field(default_factory=list)
    teams: list[TeamGoal] = field(default_factory=list)  # team goals it counts for
    milestone: Milestone | None = None


def _rows(outlook: Outlook, teams: dict[int, list[TeamGoal]], milestones: dict[int, Milestone]) -> list[GoalRow]:
    forecast = outlook.forecast
    runs = {id(run.step): run for lane in forecast.lanes for run in lane.runs} if forecast else {}
    rows = []
    for index, state in enumerate(outlook.result.goals):
        row = GoalRow(index + 1, state, teams=teams.get(state.goal.item_id, []))
        row.milestone = milestones.get(state.goal.milestone_id)
        row.steps = [(step, runs.get(id(step))) for step in state.steps]
        if forecast and not state.done:
            row.finish, row.split = forecast.finish_of(index), forecast.split(index)
        rows.append(row)
    return rows


def _page(request, view: PlanView, **context):
    outlook, team, member = view.outlook, view.team, view.member
    teams = defaultdict(list)
    if member is not None:
        for entry in own_open_parts(team, member.user):
            teams[entry.part.item_id].append(entry.goal)
    context |= {
        "plan": outlook.plan,
        "outlook": outlook,
        "result": outlook.result,
        "forecast": outlook.forecast,
        "timeline": timeline(outlook.forecast),
        "rows": _rows(outlook, teams, {state.milestone.pk: state.milestone for state in view.milestones}),
        "milestones": view.milestones,
        "can_optimize": outlook.forecast is not None and any(state.open for state in view.milestones),
        "planets": member.planets if member else [],
        "supplies": outlook.supplies if not context.get("as_template") else [],
    }
    return render(request, "planning/plan_detail.html", context)


@dataclass
class PlanView:
    """A plan worked out for the member who looks at it."""

    outlook: Outlook
    goals: list[PlanGoal]
    team: Team  # only the member it is worked out for
    member: MemberState | None  # None for a new start
    as_template: bool = False  # the goals of somebody else's plan, with the viewer's own progress
    milestones: list[MilestoneState] = field(default_factory=list)  # not of a template


def view_plan(plan: BuildPlan, viewer, now: datetime) -> PlanView:
    """What ``viewer`` may see of the plan, for the page and the MCP tool; raises ``PermissionDenied``."""
    goals, user, as_template = list(plan.goals.select_related("item")), plan.user, False
    if not plan.visible_to(viewer):
        if not plan.is_template:
            raise PermissionDenied("Diesen Ausbauplan sehen nur das Mitglied selbst, HC, HP und Admins.")
        # the goals only, worked out for the member who looks at them
        goals = [PlanGoal(pk=goal.pk, item=goal.item, amount=goal.amount) for goal in goals]
        user, as_template = viewer, True
    team = Team([user], now)
    member = None if plan.from_scratch else team.states[user.pk]
    outlook = look(plan, goals, member, team.catalog, now)
    if not as_template and viewer.can_see_economy:
        add_helpers(outlook, team.catalog, now)
    milestones = [] if as_template else milestone_states(outlook, list(plan.milestones.all()))
    return PlanView(outlook, goals, team, member, as_template, milestones)


@submit_required
def plan_detail(request, pk):
    plan = get_object_or_404(BuildPlan.objects.select_related("user"), pk=pk)
    now = timezone.now()
    view = view_plan(plan, request.user, now)
    outlook, goals, team, member = view.outlook, view.goals, view.team, view.member
    if view.as_template:
        return _page(request, view, as_template=True)
    if plan.user_id != request.user.pk:
        return _page(request, view)
    amount = request.GET.get("anzahl", "")
    context = {
        "may_change": True,
        "advice": advice(outlook, goals, team.catalog, now),
        "target_groups": target_groups(team.catalog, member.have if member else None),
        "selected": request.GET.get("ziel", ""),
        "amount": amount if amount.isdecimal() else 1,
        "order_url": order_url(outlook.result, plan.name),
        "open_orders": Order.objects.filter(requester=request.user, status=Order.Status.OPEN).count(),
    }
    return _page(request, view, **context)


@submit_required
def plan_edit(request, pk):
    plan = _own_plan(request, pk)
    form = PlanForm(request.POST or None, instance=plan)
    if request.method == "POST" and form.is_valid():
        plan = form.save(commit=False)
        plan.is_active = plan.is_active and not plan.from_scratch
        plan.save()
        BuildPlan.objects.activate_newest(request.user)
        messages.success(request, "Gespeichert.")
        return redirect(plan)
    return render(request, "planning/form.html", {"form": form, "plan": plan, "title": "Plan bearbeiten"})


@require_POST
@submit_required
def plan_activate(request, pk):
    """Make this the plan the start page, the leaders and the team goals look at."""
    plan = _own_plan(request, pk)
    if plan.from_scratch:
        messages.error(request, "Ein Neustart-Plan rechnet ab null. Nimm zuerst das Häkchen „Neustart“ weg.")
    else:
        plan.activate()
        messages.success(request, f"„{plan.name}“ ist jetzt dein aktiver Plan.")
    return redirect(plan)


@require_POST
@submit_required
def plan_copy(request, pk):
    """Copy an own plan, or one that somebody shares as a template."""
    plan = get_object_or_404(BuildPlan, pk=pk)
    if plan.user_id != request.user.pk and not plan.is_template:
        raise PermissionDenied("Dieser Plan ist keine Vorlage.")
    if not _room_for_a_plan(request):
        return redirect("plan_list")
    copy = plan.copy_for(request.user)
    BuildPlan.objects.activate_newest(request.user)
    messages.success(request, f"„{copy.name}“ angelegt.")
    return redirect(copy)


@require_POST
@submit_required
def plan_share(request, pk):
    """Offer the plan to all members as a template, or take it back."""
    plan = _own_plan(request, pk)
    plan.is_template = not plan.is_template
    plan.save(update_fields=["is_template"])
    if plan.is_template:
        messages.success(
            request, "Alle Mitglieder können die Ziele jetzt sehen und übernehmen, ohne deinen Fortschritt."
        )
    else:
        messages.success(request, "Der Plan ist keine Vorlage mehr.")
    return redirect(plan)


@require_POST
@submit_required
def plan_delete(request, pk):
    plan = _own_plan(request, pk)
    plan.delete()
    BuildPlan.objects.activate_newest(request.user)
    messages.success(request, f"Plan „{plan.name}“ gelöscht.")
    return redirect("plan_list")


# --- Goals ------------------------------------------------------------------------------------------


def _back(request, plan: BuildPlan):
    """To the page the form was on, if it names one, otherwise to the plan."""
    target = request.POST.get("zurueck", "")
    if url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(target)
    return _to_goals(plan)


@require_POST
@submit_required
def goal_add(request, pk):
    """Add a goal at the end, or in front of all others (``vorne``)."""
    plan = _own_plan(request, pk)
    form = NewGoalForm(request.POST)
    if plan.goals.count() >= MAX_GOALS:
        messages.error(request, f"Mehr als {MAX_GOALS} Ziele pro Plan gehen nicht.")
    elif form.is_valid():
        data = form.cleaned_data
        plan.add(data["item"], data["amount"], data["planet"], first=bool(request.POST.get("vorne")))
    else:
        _error_messages(request, form)
    return _to_goals(plan)


def add_to_active_plan(request, item: TechItem, amount: int, planet: str = "") -> BuildPlan:
    """``put_on_active_plan`` with its message on the next page."""
    change = put_on_active_plan(request.user, item, amount, planet)
    show = messages.error if change.refused else messages.success if change.changed else messages.info
    show(request, change.text)
    return change.plan


@require_POST
@submit_required
def plan_quick_add(request):
    """ "In meinen Plan" on any page."""
    form = NewGoalForm(request.POST)
    if form.is_valid():
        data = form.cleaned_data
        return _back(request, add_to_active_plan(request, data["item"], data["amount"], data["planet"]))
    _error_messages(request, form)
    return redirect("plan_list")


@submit_required
def goal_edit(request, pk):
    goal = _own_goal(request, pk)
    form = GoalForm(request.POST or None, instance=goal)
    if request.method == "POST" and form.is_valid():
        form.save()
        goal.plan.save(update_fields=["updated_at"])
        return _to_goals(goal.plan)
    planets = request.user.game_planets.all()
    context = {"form": form, "plan": goal.plan, "title": goal.item.name, "planets": planets}
    return render(request, "planning/form.html", context)


@require_POST
@submit_required
def goal_move(request, pk):
    """Swap a goal with the one before ("hoch") or after it, or put it first ("anfang")."""
    goal = _own_goal(request, pk)
    index = list(goal.plan.goals.all()).index(goal)
    move_goal(goal, {"anfang": 0, "hoch": index - 1}.get(request.POST.get("richtung"), index + 1))
    return _to_goals(goal.plan)


@require_POST
@submit_required
def goal_order(request, pk):
    """Store the order after a goal was dragged: ``ziele`` is a list of goal ids."""
    plan = _own_plan(request, pk)
    # a goal the page did not know yet stays behind the others
    sort_goals(plan, [int(pk) for pk in request.POST.get("ziele", "").split(",") if pk.isdecimal()])
    if request.POST.get("optimiert"):
        messages.success(request, "Die neue Reihenfolge ist gespeichert.")
    return _to_goals(plan)


@require_POST
@submit_required
def goal_done(request, pk):
    """Tick a goal off by hand, or take the tick back."""
    goal = _own_goal(request, pk)
    goal.done_at = None if goal.done_at else timezone.now()
    goal.save(update_fields=["done_at"])
    goal.plan.save(update_fields=["updated_at"])
    return _to_goals(goal.plan)


@require_POST
@submit_required
def goal_delete(request, pk):
    goal = _own_goal(request, pk)
    delete_goal(goal)
    return _to_goals(goal.plan)


# --- Milestones -------------------------------------------------------------------------------------


def _own_milestone(request, pk) -> Milestone:
    milestone = get_object_or_404(Milestone.objects.select_related("plan"), pk=pk)
    _own_plan(request, milestone.plan_id)
    return milestone


def _to_milestones(plan: BuildPlan):
    return redirect(plan.get_absolute_url() + "#meilensteine")


def _milestone_form(request, milestone: Milestone, title: str):
    form = MilestoneForm(request.POST or None, instance=milestone)
    if request.method == "POST" and form.is_valid():
        form.save()
        return _to_milestones(milestone.plan)
    return render(request, "planning/form.html", {"form": form, "plan": milestone.plan, "title": title})


@submit_required
def milestone_create(request, pk):
    plan = _own_plan(request, pk)
    try:
        milestone = new_milestone(plan)
    except PlanningError as error:
        messages.error(request, str(error))
        return _to_milestones(plan) if plan.goals.exists() else _to_goals(plan)
    return _milestone_form(request, milestone, "Neuer Meilenstein")


@submit_required
def milestone_edit(request, pk):
    return _milestone_form(request, _own_milestone(request, pk), "Meilenstein bearbeiten")


@require_POST
@submit_required
def milestone_move(request, pk):
    """More ("hoch") or less priority."""
    milestone = _own_milestone(request, pk)
    index = list(milestone.plan.milestones.all()).index(milestone)
    move_milestone(milestone, index - 1 if request.POST.get("richtung") == "hoch" else index + 1)
    return _to_milestones(milestone.plan)


@require_POST
@submit_required
def milestone_delete(request, pk):
    """The goals stay in the plan."""
    milestone = _own_milestone(request, pk)
    delete_milestone(milestone)
    return _to_milestones(milestone.plan)


@submit_required
def plan_optimize(request, pk):
    """Look for a better order of the goals and show what it changes. Stores nothing: the form on the
    page sends the order to ``goal_order``."""
    plan = _own_plan(request, pk)
    try:
        found = optimize_plan(plan, timezone.now())
    except PlanningError as error:
        messages.error(request, str(error))
        return _to_milestones(plan)
    return render(request, "planning/optimize.html", {"plan": plan, "found": found})


# --- For HP, HC and admins --------------------------------------------------------------------------


@dataclass
class Planned:
    """Something members have on their active plans."""

    item: TechItem
    entries: list[tuple[object, GoalState, datetime | None]] = field(default_factory=list)


@manager_required
def member_plans(request):
    """Who plans what, who is stuck, and what several members plan at the same time."""
    now = timezone.now()
    team = Team(team_members(), now)
    plans = defaultdict(list)
    for plan in BuildPlan.objects.filter(user__in=team.members, is_active=False):
        plans[plan.user_id].append(plan)
    rows, idle, planned = [], [], {}
    for user in team.members:
        outlook = team.outlooks[user.pk]
        if outlook.plan is None:
            idle.append((user, plans[user.pk]))
            continue
        rows.append((user, outlook, plans[user.pk]))
        for index, state in enumerate(outlook.result.goals):
            if not state.done:
                entry = planned.setdefault(state.goal.item_id, Planned(state.goal.item))
                entry.entries.append((user, state, outlook.forecast.finish_of(index)))
    context = {
        "rows": rows,
        "idle": idle,
        "planned": sorted(planned.values(), key=lambda p: (-len(p.entries), p.item.name.casefold())),
    }
    return render(request, "planning/member_plans.html", context)

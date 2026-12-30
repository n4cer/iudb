from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import AuditEvent
from accounts.permissions import manager_required, submit_required
from logistics.models import Order

from .catalog import Catalog
from .evaluate import evaluate_goals
from .forms import MAX_AMOUNT, MAX_PARTS, PartFormSet, TeamGoalForm
from .models import BuildPlan, PlanGoal, TeamAssignment, TeamGoal, TeamPart
from .orders import order_url
from .team import Team, goals_with_parts, open_parts, team_members, team_need
from .views import add_to_active_plan, target_groups

MAX_TEAM_GOALS = 30


@submit_required
def team_goals(request):
    """All open team goals at a glance, and what the member still has to do for them."""
    team = Team(team_members(), timezone.now())
    states = team.goals(goals_with_parts())
    context = {
        "states": states,
        "mine": open_parts(states, request.user),
        "closed": TeamGoal.objects.filter(closed_at__isnull=False).order_by("-closed_at")[:10],
    }
    return render(request, "planning/team.html", context)


@submit_required
def team_goal_detail(request, pk):
    """One team goal: its parts, who is how far, and what the member can do for it."""
    goal = get_object_or_404(goals_with_parts(TeamGoal.objects.all()), pk=pk)
    team = Team(team_members(), timezone.now())
    state = team.goals([goal])[0]
    mine = open_parts([state], request.user)
    need = evaluate_goals(team.states[request.user.pk], [m.state.goal for m in mine], team.catalog) if mine else None
    outlook = team.outlooks[request.user.pk]
    items = {part.item_id for part in goal.parts.all()}
    context = {
        "state": state,
        "goal": goal,
        "parts": [(part, part.of(request.user)) for part in state.parts],
        "matrix": [(user, [part.members[index] for part in state.parts]) for index, user in enumerate(team.members)],
        "result": need,
        "order_url": order_url(need, f"Teamziel {goal.title}") if need else "",
        "open_orders": Order.objects.filter(requester=request.user, status=Order.Status.OPEN).count(),
        "own_goals": [s.goal for s in outlook.result.open_goals if s.goal.item_id not in items],
        "max_amount": MAX_AMOUNT,
    }
    return render(request, "planning/team_detail.html", context)


def _team_form(request, goal: TeamGoal, title: str, first: dict[str, int] | None = None):
    """The form for a goal and its parts: (form, parts, None) once it is sent and valid, otherwise with
    the page to show. ``first``: parts to start with, number of members by item slug."""
    form = TeamGoalForm(request.POST or None, instance=goal)
    if request.method == "POST":
        parts = PartFormSet(request.POST, instance=goal, prefix="teil")
        if form.is_valid() and parts.is_valid():
            return form, parts, None
    else:
        some = [{"item": slug, "mode": TeamPart.Mode.SOME, "wanted": count} for slug, count in (first or {}).items()]
        parts = PartFormSet(instance=goal, prefix="teil", initial=some)
        parts.extra = len(some) or (0 if goal.pk else 1)
    context = {
        "form": form,
        "parts": parts,
        "title": title,
        "goal": goal if goal.pk else None,
        "target_groups": target_groups(Catalog()),
    }
    return form, parts, render(request, "planning/team_form.html", context)


@manager_required
def team_goal_create(request):
    """A new team goal. ``?teil=<slug>`` (from the plans of the members, several times) fills in the
    parts; who has one on their active plan already is assigned to it."""
    if TeamGoal.objects.open().count() >= MAX_TEAM_GOALS:
        messages.error(request, f"Mehr als {MAX_TEAM_GOALS} offene Teamziele gehen nicht.")
        return redirect("team_goals")
    slugs, first = request.GET.getlist("teil")[:MAX_PARTS], {}
    if slugs and request.method != "POST":
        planned = _planners(Team(team_members(), timezone.now()))
        first = {slug: len(planned.get(slug, ())) or 1 for slug in slugs}
    form, parts, page = _team_form(request, TeamGoal(created_by=request.user), "Neues Teamziel", first)
    if page is not None:
        return page
    with transaction.atomic():
        goal = form.save()
        _save_parts(request, goal, parts)
    AuditEvent.log(request, "teamgoal.created", f"Teamziel „{goal}“ angelegt")
    messages.success(request, "Teamziel angelegt. Betroffene Mitglieder sehen es auf der Startseite.")
    if request.POST.get("einteilen"):
        _assign_planners(request, goal)
    return redirect(goal)


def _save_parts(request, goal: TeamGoal, parts) -> None:
    parts.instance = goal
    for order, form in enumerate(parts.forms, start=1):
        form.instance.order = order
        if not form.instance.pk:
            form.instance.created_by = request.user
    parts.save()


def _planners(team: Team) -> dict[str, list]:
    """Who has an item as an open goal on their active plan, by slug."""
    result: dict[str, list] = {}
    for user in team.members:
        for state in team.outlooks[user.pk].result.open_goals:
            users = result.setdefault(state.goal.item.slug, [])
            if user not in users:
                users.append(user)
    return result


def _assign_planners(request, goal: TeamGoal) -> None:
    """Members whose active plan has a part for some members already take it on."""
    parts = list(goal.parts.filter(mode=TeamPart.Mode.SOME).select_related("item"))
    if not parts:
        return
    planned = _planners(Team(team_members(), timezone.now()))
    found = [TeamAssignment(part=part, user=user) for part in parts for user in planned.get(part.item.slug, ())]
    TeamAssignment.objects.bulk_create(found)
    if found:
        names = ", ".join(sorted({str(assignment.user) for assignment in found}, key=str.casefold))
        messages.info(request, f"Gleich eingeteilt, weil es schon auf ihrem Plan steht: {names}.")


def _open_goal(request, pk) -> TeamGoal | None:
    goal = get_object_or_404(TeamGoal, pk=pk)
    if goal.closed_at:
        messages.error(request, "Dieses Teamziel ist schon abgeschlossen.")
        return None
    return goal


@manager_required
def team_goal_edit(request, pk):
    goal = _open_goal(request, pk)
    if goal is None:
        return redirect("team_goals")
    form, parts, page = _team_form(request, goal, "Teamziel bearbeiten")
    if page is not None:
        return page
    with transaction.atomic():
        form.save()
        _save_parts(request, goal, parts)
    AuditEvent.log(request, "teamgoal.edited", f"Teamziel „{goal}“ geändert")
    messages.success(request, "Gespeichert.")
    return redirect(goal)


@require_POST
@manager_required
def team_goal_close(request, pk):
    """Close a goal, or open it again (``oeffnen``)."""
    goal = get_object_or_404(TeamGoal, pk=pk)
    reopen = bool(request.POST.get("oeffnen"))
    if reopen != (goal.closed_at is None):
        goal.closed_at = None if reopen else timezone.now()
        goal.save(update_fields=["closed_at"])
        verb = "wieder geöffnet" if reopen else "abgeschlossen"
        AuditEvent.log(request, "teamgoal.reopened" if reopen else "teamgoal.closed", f"Teamziel „{goal}“ {verb}")
        messages.success(request, f"Teamziel {verb}.")
    return redirect(goal if reopen else "team_goals")


@require_POST
@manager_required
def team_goal_delete(request, pk):
    goal = get_object_or_404(TeamGoal, pk=pk)
    goal.delete()
    AuditEvent.log(request, "teamgoal.deleted", f"Teamziel „{goal}“ gelöscht")
    messages.success(request, f"Teamziel „{goal}“ gelöscht.")
    return redirect("team_goals")


def _open_part(request, pk) -> TeamPart | None:
    part = get_object_or_404(TeamPart.objects.select_related("goal", "item"), pk=pk)
    return part if _open_goal(request, part.goal_id) is not None else None


def _amount(request, name: str, highest: int = MAX_AMOUNT) -> int:
    text = request.POST.get(name, "").strip()
    return min(int(text), highest) if text.isdecimal() and len(text) < 10 else 0


@require_POST
@submit_required
def team_part_assign(request, pk):
    """Take on a part, or give it back (``weg``). Whoever does it for themselves gets it on their
    active plan as well. For others only admins, HP and HC (``mitglied``)."""
    part = _open_part(request, pk)
    if part is None:
        return redirect("team_goals")
    chosen = request.POST.get("mitglied") or str(request.user.pk)
    user = next((member for member in team_members() if str(member.pk) == chosen), None)
    if user is None:
        messages.error(request, "Bitte ein aktives Mitglied wählen.")
        return redirect(part.goal)
    if user != request.user and not request.user.can_manage_members:
        raise PermissionDenied("Andere einteilen können nur Admins, HP und HC.")
    if part.for_everyone:
        messages.info(request, "Dieser Teil gilt schon für alle Mitglieder.")
        return redirect(part.goal)
    if request.POST.get("weg"):
        TeamAssignment.objects.filter(part=part, user=user).delete()
        verb = "entfernt"
        if user == request.user:
            kept = PlanGoal.objects.filter(plan__user=user, plan__is_active=True, item=part.item, done_at=None).exists()
            rest = " In deinem Plan steht das Ziel weiterhin." if kept else ""
            messages.info(request, f"„{part.item.name}“ ist nicht mehr dein Teil.{rest}")
        if part.created_by_id == user.pk and not user.can_manage_members and not part.assignments.exists():
            part.delete()  # the member's own contribution, and nobody else joined
    else:
        amount = _amount(request, "anzahl", part.amount) if part.together else None
        if part.together and not amount:
            messages.error(request, "Bitte angeben, wie viele du beisteuerst.")
            return redirect(part.goal)
        TeamAssignment.objects.update_or_create(part=part, user=user, defaults={"amount": amount})
        verb = "eingeteilt"
        if user == request.user:
            add_to_active_plan(request, part.item, amount or part.amount)
    if user != request.user:
        AuditEvent.log(request, "teamgoal.assigned", f"{user} für „{part}“ im Teamziel „{part.goal}“ {verb}")
    return redirect(part.goal)


@require_POST
@submit_required
def team_part_done(request, pk):
    """The member ticks a part off for themselves, or takes the tick back."""
    part = _open_part(request, pk)
    if part is None:
        return redirect("team_goals")
    assignment = TeamAssignment.objects.filter(part=part, user=request.user).first()
    if part.together:
        messages.error(request, "Hier zählt, was alle zusammen haben; abhaken geht nicht.")
        return redirect(part.goal)
    if assignment is None and not part.for_everyone:
        messages.error(request, "Übernimm den Teil zuerst.")
        return redirect(part.goal)
    if part.for_everyone and assignment is not None and assignment.done_at:
        assignment.delete()  # it only carried the tick
        return redirect(part.goal)
    assignment = assignment or TeamAssignment(part=part, user=request.user)
    assignment.done_at = None if assignment.done_at else timezone.now()
    assignment.save()
    return redirect(part.goal)


@require_POST
@submit_required
def team_goal_contribute(request, pk):
    """A goal of the member's active plan becomes a part of the team goal, so that several members'
    own goals add up to one. If the part is there already, they join it."""
    goal = _open_goal(request, pk)
    if goal is None:
        return redirect("team_goals")
    chosen = request.POST.get("ziel", "")
    active = BuildPlan.objects.active_of(request.user)
    own = PlanGoal.objects.filter(plan=active, pk=chosen if chosen.isdecimal() else 0).select_related("item").first()
    if own is None:
        messages.error(request, "Bitte ein Ziel aus deinem aktiven Plan wählen.")
        return redirect(goal)
    parts = list(goal.parts.filter(item=own.item))
    if any(part.for_everyone for part in parts):
        messages.info(request, f"„{own.item.name}“ gilt in diesem Teamziel schon für alle.")
        return redirect(goal)
    together = next((part for part in parts if part.together), None)
    part = together or next((part for part in parts if part.amount == own.amount), None)
    with transaction.atomic():
        if part is None:
            if goal.parts.count() >= MAX_PARTS:
                messages.error(request, f"Mehr als {MAX_PARTS} Teile gehen nicht.")
                return redirect(goal)
            order = max((entry.order for entry in goal.parts.all()), default=0) + 1
            part = TeamPart.objects.create(
                goal=goal,
                item=own.item,
                amount=own.amount,
                mode=TeamPart.Mode.SOME,
                wanted=1,
                order=order,
                created_by=request.user,
            )
        elif not part.together and not part.assignments.filter(user=request.user).exists():
            # another member's own goal adds a place, unless one is still free
            if part.assignments.count() >= (part.wanted or 1):
                part.wanted = part.assignments.count() + 1
                part.save(update_fields=["wanted"])
        amount = min(own.amount, part.amount) if part.together else None
        TeamAssignment.objects.update_or_create(part=part, user=request.user, defaults={"amount": amount})
    messages.success(request, f"„{own.item.name}“ zählt jetzt für „{goal}“.")
    return redirect(goal)


@manager_required
def team_need_view(request):
    """What every member and all together still need for the team goals."""
    team = Team(team_members(), timezone.now())
    states = team.goals(goals_with_parts())
    return render(request, "planning/team_need.html", {"need": team_need(team, states) if states else None})

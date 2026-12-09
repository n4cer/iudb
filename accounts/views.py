from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import InviteForm, LeaderMemberEditForm, MemberEditForm, ProfileForm, RegisterForm
from .models import AuditEvent, Invite, User
from .permissions import admin_required, manager_required

RANK_ORDER = {User.GameRank.HP: 0, User.GameRank.HC: 1, User.GameRank.MEMBER: 2, "": 3}


@login_not_required
def register(request, token):
    invite = Invite.find_valid(token)
    if invite is None:
        return render(request, "accounts/invite_invalid.html", status=410)
    if request.user.is_authenticated:
        messages.info(request, "Du bist bereits angemeldet.")
        return redirect("home")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            invite = Invite.objects.select_for_update().get(pk=invite.pk)
            if not invite.is_valid:
                return render(request, "accounts/invite_invalid.html", status=410)
            user = form.save(commit=False)
            user.role = invite.role
            user.save()
            invite.used_by = user
            invite.used_at = timezone.now()
            invite.save(update_fields=["used_by", "used_at"])
        AuditEvent.log(request, "account.registered", f"{user.username} hat sich registriert", user=user)
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(request, f"Willkommen, {user.username}!")
        return redirect("home")
    return render(request, "accounts/register.html", {"form": form, "invite": invite})


def profile(request):
    form = ProfileForm(request.POST or None, instance=request.user)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Profil gespeichert.")
        return redirect("profile")
    return render(request, "accounts/profile.html", {"form": form})


def member_list(request):
    members = list(User.objects.all())
    if not request.user.can_manage_members:
        members = [m for m in members if m.is_active]
    members.sort(key=lambda m: (not m.is_active, RANK_ORDER.get(m.game_rank, 3), m.username.lower()))
    for member in members:
        member.editable = request.user.can_edit_member(member)
    return render(request, "accounts/member_list.html", {"members": members})


@manager_required
def member_edit(request, pk):
    member = get_object_or_404(User, pk=pk)
    if not request.user.can_edit_member(member):
        raise PermissionDenied("Diesen Eintrag darfst du nicht bearbeiten.")
    form_class = MemberEditForm if request.user.is_alliance_admin else LeaderMemberEditForm
    form = form_class(request.POST or None, instance=member, acting_user=request.user)
    if request.method == "POST" and form.is_valid():
        changed = {field: form.cleaned_data[field] for field in form.changed_data if field != "notes"}
        member = form.save(commit=False)
        if "game_rank" in form.changed_data:
            member.game_rank_updated_at = timezone.now()
        member.save()
        if changed:
            AuditEvent.log(request, "member.changed", f"{member.username} geändert", data=changed)
        messages.success(request, f"{member.username} gespeichert.")
        return redirect("member_list")
    return render(request, "accounts/member_edit.html", {"form": form, "member": member})


@manager_required
def invite_list(request):
    allow_admin = request.user.is_alliance_admin
    form = InviteForm(request.POST or None, allow_admin=allow_admin)
    new_link = None
    if request.method == "POST" and form.is_valid():
        invite, token = Invite.create(
            created_by=request.user,
            role=form.cleaned_data["role"],
            note=form.cleaned_data["note"],
            days=form.cleaned_data["days"],
        )
        new_link = request.build_absolute_uri(reverse("register", args=[token]))
        AuditEvent.log(request, "invite.created", f"Einladung erstellt: {invite}")
        form = InviteForm(allow_admin=allow_admin)
    invites = Invite.objects.select_related("created_by", "used_by")[:100]
    return render(request, "accounts/invite_list.html", {"form": form, "invites": invites, "new_link": new_link})


@manager_required
@require_POST
def invite_revoke(request, pk):
    invite = get_object_or_404(Invite, pk=pk)
    if invite.role == User.Role.ADMIN and not request.user.is_alliance_admin:
        raise PermissionDenied("Admin-Einladungen kann nur ein Admin widerrufen.")
    if invite.is_valid:
        invite.revoked = True
        invite.save(update_fields=["revoked"])
        AuditEvent.log(request, "invite.revoked", f"Einladung widerrufen: {invite}")
        messages.success(request, "Einladung widerrufen.")
    return redirect("invite_list")


@admin_required
def audit_log(request):
    events = AuditEvent.objects.select_related("user")[:300]
    return render(request, "accounts/audit_log.html", {"events": events})

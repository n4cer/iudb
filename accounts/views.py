from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .forms import InviteForm, MemberEditForm, ProfileForm, RegisterForm
from .models import AuditEvent, Invite, User
from .permissions import admin_required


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
    members = User.objects.order_by("-is_active", "username")
    if not request.user.is_alliance_admin:
        members = members.filter(is_active=True)
    return render(request, "accounts/member_list.html", {"members": members})


@admin_required
def member_edit(request, pk):
    member = get_object_or_404(User, pk=pk)
    form = MemberEditForm(request.POST or None, instance=member, acting_user=request.user)
    if request.method == "POST" and form.is_valid():
        changed = {field: form.cleaned_data[field] for field in form.changed_data if field != "notes"}
        form.save()
        if changed:
            AuditEvent.log(request, "member.changed", f"{member.username} geändert", data=changed)
        messages.success(request, f"{member.username} gespeichert.")
        return redirect("member_list")
    return render(request, "accounts/member_edit.html", {"form": form, "member": member})


@admin_required
def invite_list(request):
    form = InviteForm(request.POST or None)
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
        form = InviteForm()
    invites = Invite.objects.select_related("created_by", "used_by")[:100]
    return render(request, "accounts/invite_list.html", {"form": form, "invites": invites, "new_link": new_link})


@admin_required
@require_POST
def invite_revoke(request, pk):
    invite = get_object_or_404(Invite, pk=pk)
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

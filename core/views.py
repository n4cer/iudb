import hmac
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache

from accounts.models import AuditEvent
from accounts.permissions import admin_required
from ingest.models import Paste
from logistics.models import Order
from planning.team import Team
from scans.models import GeoScan, Planet
from scans.queries import best_free_planets, rated_scans
from techtree.models import OwnedTech, TechItem
from universe.models import Alliance, Player, Reservation

from .forms import SiteSettingsForm
from .metrics import render_metrics
from .models import SiteSettings
from .navigation import Menu
from .search import search as find
from .todo import acted_for, todos


def home(request):
    """Start page: what waits for the member, their plan, key figures and what is new."""
    now = timezone.now()
    team = Team([request.user], now) if request.user.can_submit else None
    known = TechItem.objects.filter(is_placeholder=False).count()
    owned = OwnedTech.objects.filter(user=request.user).count()
    recent_pastes = list(Paste.objects.select_related("submitted_by").order_by("-submitted_at")[:8])
    waiting = todos(request.user, now, team)
    if request.acting_admin is None:
        waiting += acted_for(request.user, now)
    context = {
        "todos": waiting,
        "outlook": team.outlooks[request.user.pk] if team else None,
        "planet_count": Planet.objects.count(),
        "geoscan_count": GeoScan.objects.surveyed().count(),
        "geoscans_week": GeoScan.objects.surveyed().filter(paste__submitted_at__gte=now - timedelta(days=7)).count(),
        "techitem_count": known,
        "owned_count": owned,
        "owned_percent": min(100, round(100 * owned / known)) if known else 0,
        "player_count": Player.objects.count(),
        "alliance_count": Alliance.objects.count(),
        "open_orders": Order.objects.filter(status=Order.Status.OPEN).count(),
        "best_free": best_free_planets(request.user),
        "recent_scans": rated_scans(
            GeoScan.objects.surveyed().select_related("planet", "submitted_by").order_by("-reported_at")[:6]
        ),
        "recent_pastes": recent_pastes,
        "last_paste": recent_pastes[0] if recent_pastes else None,
        "my_reservations": Reservation.objects.active()
        .filter(user=request.user)
        .select_related("planet")
        .order_by("expires_at")[:5],
    }
    return render(request, "core/home.html", context)


def search(request):
    """Quick search over pages and data; the dialog of the menu only takes the hits (htmx)."""
    query = request.GET.get("q", "").strip()
    context = {"groups": find(request.user, Menu(request.user, request.path), query), "query": query}
    return render(request, "core/_hits.html" if request.headers.get("HX-Request") else "core/search.html", context)


@admin_required
def site_settings(request):
    obj = SiteSettings.load()
    form = SiteSettingsForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid():
        form.save()
        AuditEvent.log(request, "settings.changed", "Einstellungen geändert", data=form.cleaned_data)
        messages.success(request, "Einstellungen gespeichert.")
        return redirect("site_settings")
    return render(request, "core/settings.html", {"form": form})


@login_not_required
def healthz(request):
    return HttpResponse("ok", content_type="text/plain")


@login_not_required
@never_cache
def metrics(request):
    """Prometheus metrics. Off unless IUDB_METRICS_TOKEN is set; then a bearer token is required.

    Answers 404 both when disabled and for a wrong token, so the endpoint does not reveal itself.
    """
    token = settings.IUDB_METRICS_TOKEN
    if not token:
        raise Http404
    header = request.headers.get("Authorization", "")
    scheme, _, given = header.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(given.strip().encode(), token.encode()):
        raise Http404
    return HttpResponse(render_metrics(), content_type="text/plain; version=0.0.4; charset=utf-8")

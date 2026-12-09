from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.http import HttpResponse
from django.shortcuts import redirect, render

from accounts.models import AuditEvent
from accounts.permissions import admin_required
from ingest.models import Paste
from scans.models import GeoScan, Planet
from techtree.models import TechItem

from .forms import SiteSettingsForm
from .models import SiteSettings


def home(request):
    context = {
        "planet_count": Planet.objects.count(),
        "geoscan_count": GeoScan.objects.count(),
        "techitem_count": TechItem.objects.filter(is_placeholder=False).count(),
        "recent_pastes": Paste.objects.select_related("submitted_by").order_by("-submitted_at")[:8],
        "recent_scans": GeoScan.objects.select_related("planet", "submitted_by").order_by("-reported_at")[:8],
    }
    return render(request, "core/home.html", context)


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

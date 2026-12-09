import csv

from django.core.paginator import Paginator
from django.db.models import Prefetch
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from core.models import SiteSettings
from universe.models import Reservation

from .filters import ScanFilterForm
from .models import Planet
from .rating import rate


def _filtered(request):
    form = ScanFilterForm(request.GET or None)
    planets = (
        Planet.objects.filter(latest_geoscan__isnull=False)
        .select_related("latest_geoscan", "latest_geoscan__submitted_by", "occupation__owner__alliance")
        .prefetch_related(
            Prefetch(
                "reservations",
                queryset=Reservation.objects.active().select_related("user"),
                to_attr="active_reservations",
            )
        )
    )
    return form, form.filter(planets)


def scan_list(request):
    form, planets = _filtered(request)
    page = Paginator(planets, 100).get_page(request.GET.get("page"))
    site = SiteSettings.load()
    rows = [(planet, rate(planet.latest_geoscan, site)) for planet in page]
    context = {"form": form, "page": page, "rows": rows, "sort": request.GET.get("sort", "life")}
    template = "scans/_scan_table.html" if request.headers.get("HX-Request") else "scans/scan_list.html"
    return render(request, template, context)


def planet_detail(request, galaxy, system, position):
    planet = get_object_or_404(Planet, galaxy=galaxy, system=system, position=position)
    scans = planet.geoscans.select_related("submitted_by", "paste").order_by("-reported_at")
    site = SiteSettings.load()
    occupation = getattr(planet, "occupation", None)
    context = {
        "planet": planet,
        "scans": [(scan, rate(scan, site)) for scan in scans],
        "occupation": occupation,
        "reservation": Reservation.objects.active().filter(planet=planet).select_related("user").first(),
    }
    return render(request, "scans/planet_detail.html", context)


def scan_csv(request):
    _, planets = _filtered(request)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    stamp = timezone.localtime().strftime("%Y-%m-%d")
    response["Content-Disposition"] = f'attachment; filename="geoscans-{stamp}.csv"'
    response.write("\ufeff")  # BOM so Excel shows umlauts correctly
    writer = csv.writer(response, delimiter=";")
    writer.writerow(
        [
            "Koordinaten",
            "Planetentyp",
            "Lebensbedingungen",
            "Bewertung",
            "Eisvorkommen",
            "Eisendichte",
            "Chemiedichte",
            "Eisdichte",
            "Gravitation",
            "Mond",
            "Besonderheiten",
            "Berichtszeit",
            "Eingefügt von",
        ]
    )
    site = SiteSettings.load()
    for planet in planets:
        scan = planet.latest_geoscan
        writer.writerow(
            [
                planet.coords,
                scan.planet_type,
                _num(scan.life_conditions),
                rate(scan, site)[1],
                scan.ice_amount if scan.ice_amount is not None else "",
                _num(scan.iron_density),
                _num(scan.chem_density),
                _num(scan.ice_density),
                _num(scan.gravity),
                {True: "ja", False: "nein"}.get(scan.has_moon, ""),
                scan.specials,
                timezone.localtime(scan.reported_at).strftime("%d.%m.%Y %H:%M"),
                scan.submitted_by.username if scan.submitted_by else "",
            ]
        )
    return response


def _num(value):
    if value is None:
        return ""
    return f"{value:g}".replace(".", ",")

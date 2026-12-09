import pytest
from django.urls import reverse

from core.models import SiteSettings
from ingest.services import submit
from scans.models import Planet
from scans.rating import rate
from tests.helpers import fixture_text

pytestmark = pytest.mark.django_db


@pytest.fixture
def scans(member):
    submit(fixture_text("synthetic_geo_report_new.txt"), member)
    submit(fixture_text("synthetic_geo_two_reports.txt"), member)
    submit(fixture_text("synthetic_geo_report_inline.txt"), member)


def test_rating_thresholds(scans):
    site = SiteSettings.load()
    ratings = {p.coords: rate(p.latest_geoscan, site)[0] for p in Planet.objects.all()}
    assert ratings == {"2:99:7": "medium", "2:99:1": "medium", "2:101:4": "ice", "2:100:3": "medium"}
    site.rating_very_good_min = 125
    site.save()
    assert rate(Planet.objects.get(system=99, position=7).latest_geoscan)[0] == "very-good"


def test_scan_list_filters_and_sorting(member_client, scans):
    response = member_client.get(reverse("scan_list"), {"min_life": 110, "sort": "life"})
    body = response.content.decode()
    assert response.status_code == 200
    assert body.index("2:99:7") < body.index("2:100:3")
    assert "2:99:1" not in body
    response = member_client.get(reverse("scan_list"), {"moon": "1"})
    assert "2:99:1" in response.content.decode()
    assert "2:99:7" not in response.content.decode()


def test_htmx_returns_partial(member_client, scans):
    response = member_client.get(reverse("scan_list"), HTTP_HX_REQUEST="true")
    assert "<html" not in response.content.decode()
    assert "2:99:7" in response.content.decode()


def test_planet_detail_and_csv(member_client, scans):
    response = member_client.get(reverse("planet_detail", args=[2, 99, 7]))
    assert response.status_code == 200
    csv = member_client.get(reverse("scan_csv")).content.decode("utf-8-sig")
    assert csv.splitlines()[0].startswith("Koordinaten;Planetentyp")
    assert "2:99:7;Steinplanet;130;mittel;500000;94;112;40;0,89;nein" in csv


def test_filter_by_special_property(member_client, member):
    submit(fixture_text("geo_report_gold_2026-12-08.txt"), member)
    submit(fixture_text("geo_report_spring_2026-12-08.txt"), member)
    body = member_client.get(reverse("scan_list"), {"special": "gold"}).content.decode()
    assert "3:42:5" in body and "3:42:10" not in body

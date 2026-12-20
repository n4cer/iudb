"""Path planner: compare costs with the planet's stock and pre-fill an order for what is missing."""

from urllib.parse import parse_qs, urlparse

import pytest
from django.urls import reverse

from economy.models import PlanetStatus
from ingest.services import submit
from techtree.models import Cost, Resource, TechItem

from .helpers import fixture_text

pytestmark = pytest.mark.django_db

OVERVIEW = "research_overview_2026-12-09.txt"  # sidebar: 7.163 Eisen


@pytest.fixture
def target():
    item = TechItem.objects.create(name="Große Forschung", slug="grosse-forschung", fp=100)
    Cost.objects.create(item=item, resource=Resource.for_name("Eisen"), amount=10000)
    return item


def test_planner_shows_missing_resources_and_order_link(member_client, member, target):
    submit(fixture_text(OVERVIEW), member)
    status = PlanetStatus.objects.get(is_latest=True)
    have = status.resources["eisen"]["amount"]
    supply = member_client.get(reverse("planner"), {"ziel": target.slug}).context["supply"]
    row = supply["rows"][0]
    assert (row["need"], row["have"], row["missing"]) == (10000, have, 10000 - have)
    query = parse_qs(urlparse(supply["order_url"]).query)
    eisen = Resource.objects.get(key="eisen")
    assert query[f"res_{eisen.pk}"] == [str(10000 - have)]
    assert query["ziel"] == [status.coords]
    assert query["zweck"] == ["Pfadplaner: Große Forschung"]


def test_no_order_link_when_stock_suffices(member_client, member, target):
    submit(fixture_text(OVERVIEW), member)
    Cost.objects.filter(item=target).update(amount=1)
    supply = member_client.get(reverse("planner"), {"ziel": target.slug}).context["supply"]
    assert supply["rows"][0]["missing"] == 0
    assert supply["order_url"] is None


def test_no_supply_without_planet_status(member_client, target):
    assert member_client.get(reverse("planner"), {"ziel": target.slug}).context["supply"] is None


def test_order_form_is_prefilled_from_link(member_client):
    eisen = Resource.for_name("Eisen")
    response = member_client.get(
        reverse("order_create"), {f"res_{eisen.pk}": "2837", "ziel": "3:42:3", "zweck": "Pfadplaner: X"}
    )
    form = response.context["form"]
    assert form.initial[f"res_{eisen.pk}"] == 2837
    assert form.initial["target"] == "3:42:3"
    assert form.initial["purpose"] == "Pfadplaner: X"

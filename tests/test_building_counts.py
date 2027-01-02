"""Totals of the members' buildings, added up from the lists of their planets."""

from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import SiteSettings
from mcp.tools import TOOLS, Context
from techtree.building_counts import building_counts
from techtree.models import MemberPlanet, OwnedTech
from universe.models import Occupation, Player

from .test_build_plan import make_item, make_planet

pytestmark = pytest.mark.django_db


@pytest.fixture
def mine():
    return make_item("Mine")


def count_of(user, item):
    found = building_counts([user])[user.pk].get(item.pk)
    return found and (found.count, found.at_least)


@pytest.fixture
def two_planets(member, mine):
    make_planet(member, {mine: 29})
    return make_planet(member, {mine: 10}, coords=(3, 41, 8), game_id=2)


def test_lists_of_all_planets_give_the_total(member, mine, two_planets, member_client):
    assert count_of(member, mine) == (39, False)
    page = member_client.get(reverse("member_buildings")).content.decode()
    assert ">39</span>" in page and "≥&nbsp;" not in page


def test_planet_without_a_list_makes_it_a_lower_limit(member, mine, two_planets, member_client):
    MemberPlanet.objects.filter(pk=two_planets.pk).update(buildings_seen_at=None)
    two_planets.buildings.all().delete()
    assert count_of(member, mine) == (29, True)
    assert "≥&nbsp;29<" in member_client.get(reverse("member_buildings")).content.decode()
    ctx = Context(user=member, site=SiteSettings.load(), base_url=str)
    (entry,) = TOOLS["member_buildings"].run(ctx, {"building": "mine"})["buildings"]
    assert (entry["members"][0]["count"], entry["members"][0]["at_least"]) == (29, True)


def test_planet_known_from_the_galaxy_only(member, mine, two_planets):
    from scans.models import Planet

    owner = Player.objects.create(name=member.username.upper())
    planet = Planet.objects.create(galaxy=5, system=5, position=5)
    Occupation.objects.create(planet=planet, owner=owner, seen_at=timezone.now())
    assert count_of(member, mine) == (39, True)


def test_hidden_types_matter_only_where_the_building_is_not_listed(member, mine, two_planets):
    lab = make_item("Labor")
    MemberPlanet.objects.filter(pk=two_planets.pk).update(buildings_hidden=3)
    first = MemberPlanet.objects.exclude(pk=two_planets.pk).get()
    first.buildings.create(item=lab, game_id=lab.slug, name=lab.name, count=4)
    assert count_of(member, mine) == (39, False)
    assert count_of(member, lab) == (4, True)


def test_total_of_the_building_json(member, mine, two_planets):
    now = timezone.now()
    mark = OwnedTech.objects.filter(user=member, item=mine)
    mark.update(count=50, counted_at=now + timedelta(hours=1))
    assert count_of(member, mine) == (50, False)
    mark.update(counted_at=now - timedelta(hours=1))  # all lists are newer: buildings were torn down
    assert count_of(member, mine) == (39, False)
    MemberPlanet.objects.create(user=member, game_id=3)  # not every planet has a list
    assert count_of(member, mine) == (50, False)
    mark.update(count=30)
    assert count_of(member, mine) == (39, True)


def test_mark_without_a_list_stays_a_tick(member, mine):
    OwnedTech.objects.create(user=member, item=mine)
    assert count_of(member, mine) == (None, False)

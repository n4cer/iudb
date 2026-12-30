"""The menu: areas, tabs, rights and numbers, and the quick search over everything."""

import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import SiteSettings
from core.navigation import ALL_AREAS, Menu, locate, nav_section
from core.search import search
from fleet.models import ForeignFleet, PlanetWatch
from logistics.models import Offer, Order
from planning.models import BuildPlan, TeamGoal
from scans.models import Planet
from techtree.models import TechItem
from universe.models import Alliance, Occupation, Player

pytestmark = pytest.mark.django_db

HOME = {"galaxy": 3, "system": 42, "position": 3}


def names(area):
    return [entry.page.name for entry in area.pages]


# --- areas and tabs ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "area"),
    [
        ("/", ""),
        ("/sondierungen/planet/2/99/7/", "scans"),
        ("/techtree/biosphaeren/", "tech"),
        ("/techtree/planer/", "planning"),
        ("/techtree/mitglieder/", "members"),
        ("/ausbauplan/7/", "planning"),
        ("/ausbauplan/team/7/", "planning"),
        ("/universum/spieler/3/", "universe"),
        ("/universum/system/3/42/", "universe"),
        ("/bestellungen/transfers/", "economy"),
        ("/flotte/abwehr/7/", "fleet"),
        ("/einfuegen/", "paste"),
        ("/konto/profil/", "account"),
    ],
)
def test_every_address_belongs_to_an_area(path, area):
    assert nav_section(path) == area


def test_a_detail_page_belongs_to_the_nearest_list():
    assert locate("/ausbauplan/7/") == ("planning", "plan_list")
    assert locate("/ausbauplan/team/7/") == ("planning", "team_goals")
    assert locate("/ausbauplan/mitglieder/") == ("planning", "member_plans")


@pytest.mark.parametrize("who", ["admin_user", "leader", "member", "guest"])
def test_the_menu_has_exactly_the_pages_somebody_may_open(client, who, request):
    user = request.getfixturevalue(who)
    client.force_login(user)
    shown = {name for area in Menu(user, "/").everything for name in names(area)}
    for page in (page for area in ALL_AREAS for page in area.pages):
        status = client.get(reverse(page.name)).status_code
        assert status == (200 if page.name in shown else 403), page.name


def test_guests_see_no_empty_area(guest):
    menu = Menu(guest, reverse("scan_list"))
    assert "fleet" not in [entry.area.key for entry in menu.areas]
    assert names(next(entry for entry in menu.areas if entry.area.key == "planning")) == ["planner"]
    site = SiteSettings.load()
    site.guests_see_economy = True
    site.save()
    assert "fleet" in [entry.area.key for entry in Menu(guest, "/").areas]


def test_the_current_page_is_marked_in_menu_and_tabs(member_client):
    html = member_client.get(reverse("scan_unscanned")).content.decode()
    assert re.search(r'class="area-link" aria-current="true">.*?<span>Sondierungen</span>', html)
    link = f'<a href="{reverse("scan_unscanned")}" aria-current="page"'
    assert html.count(link) == 2  # in the menu and in the tabs
    assert html.count('aria-current="page"') == 2
    assert '<nav class="tabs" aria-label="Sondierungen">' in html


def test_a_detail_page_marks_its_tab_as_the_place_not_as_the_page(member_client, member):
    plan = BuildPlan.objects.create(user=member, name="Werft")
    html = member_client.get(plan.get_absolute_url()).content.decode()
    tabs = html[html.index('<nav class="tabs"') :]
    assert f'<a href="{reverse("plan_list")}" aria-current="true"' in tabs[: tabs.index("</nav>")]


def test_no_tabs_where_there_is_nothing_to_switch_to(member_client, guest, client):
    assert '<nav class="tabs"' not in member_client.get(reverse("home")).content.decode()
    client.force_login(guest)
    assert '<nav class="tabs"' not in client.get(reverse("planner")).content.decode()


def test_the_login_page_has_no_menu(client, db):
    html = client.get(reverse("login")).content.decode()
    assert 'id="mainnav"' not in html and 'class="bottombar"' not in html


def test_open_orders_and_warnings_are_counted(member_client, member, guest):
    Order.objects.create(requester=member, **HOME)
    Order.objects.create(requester=member, status=Order.Status.DONE, **HOME)
    Offer.objects.create(provider=member, **HOME)
    now = timezone.now()
    watch = PlanetWatch.objects.create(user=member, observed_at=now, **HOME)
    soon = now + timedelta(hours=2)
    ForeignFleet.objects.create(watch=watch, arrival_at=soon, diplomacy="war")
    ForeignFleet.objects.create(watch=watch, arrival_at=soon, diplomacy="own")
    ForeignFleet.objects.create(watch=watch, arrival_at=soon, recalled=True)
    ForeignFleet.objects.create(watch=watch, arrival_at=now - timedelta(hours=1))

    areas = {entry.area.key: entry for entry in Menu(member, "/").areas}
    counts = {entry.page.name: entry.count for area in areas.values() for entry in area.pages if entry.count}
    assert counts == {"order_list": 1, "offer_list": 1, "incoming_fleets": 1}
    assert (areas["fleet"].alarm, areas["economy"].alarm) == (1, 0)  # an open order is no warning
    assert 'class="count alarm"' in member_client.get(reverse("home")).content.decode()
    assert "incoming_fleets" not in [name for area in Menu(guest, "/").areas for name in names(area)]


# --- search -----------------------------------------------------------------------------------------


def find(user, text):
    """{group: titles}"""
    return {group.label: [hit.title for hit in group.hits] for group in search(user, Menu(user, "/"), text)}


@pytest.fixture
def world(member):
    alliance = Alliance.objects.create(tag="ABC", name="Außenposten")
    player = Player.objects.create(name="SpielerÄ", alliance=alliance)
    planet = Planet.objects.create(planet_type="Eisplanet", **HOME)
    Occupation.objects.create(planet=planet, owner=player, planet_name="Eisheim", seen_at=timezone.now())
    TechItem.objects.create(name="Große Werft", slug="grosse-werft", kind="building")
    TechItem.objects.create(name="Alte Werft", slug="alte-werft", kind="building", is_placeholder=True)


def test_search_finds_pages_by_their_name_and_by_other_words(member):
    assert find(member, "geoscans")["Seiten"] == ["Geoscans"]
    assert find(member, "Regierung") == {"Seiten": ["Staatsformen"]}
    assert "Pfadplaner" in find(member, "planung ziel")["Seiten"]  # every word has to fit


@pytest.mark.parametrize("text", ["3:42:3", " 3 42 3 ", "3.42.3", "3-42-3"])
def test_search_opens_coordinates(member, world, text):
    assert find(member, text)["Koordinaten"] == ["Planet 3:42:3", "System 3:42"]


def test_search_for_a_system(member, world):
    assert find(member, "3:42") == {"Koordinaten": ["System 3:42"]}
    assert find(member, "3:42:9")["Koordinaten"] == ["System 3:42"]  # nobody has seen that planet yet


def test_search_finds_players_planets_alliances_and_items(member, world):
    assert find(member, "spielerä")["Spieler"] == ["SpielerÄ"]  # SQLite knows no case for "Ä"
    assert find(member, "eishe")["Planeten"] == ["Eisheim"]
    assert find(member, "abc")["Allianzen"] == ["[ABC] Außenposten"]
    assert find(member, "werft") == {"Techtree": ["Große Werft"]}  # no placeholder


def test_a_name_that_starts_with_the_text_comes_first(member):
    for name in ("Kleine Mine", "Mine", "Eisenmine", "Minenleger"):
        TechItem.objects.create(name=name, slug=name.lower().replace(" ", "-"), kind="building")
    assert find(member, "mine")["Techtree"] == ["Mine", "Minenleger", "Eisenmine", "Kleine Mine"]


def test_search_shows_only_what_somebody_may_open(member, make_user, guest):
    BuildPlan.objects.create(user=member, name="Weg zur Kolonie")
    TeamGoal.objects.create(title="Erste Kolonie")
    TeamGoal.objects.create(title="Alte Kolonie", closed_at=timezone.now())
    assert find(member, "kolonie") == {"Pläne und Teamziele": ["Erste Kolonie", "Weg zur Kolonie"]}
    assert find(make_user("anderer"), "kolonie") == {"Pläne und Teamziele": ["Erste Kolonie"]}
    assert find(guest, "kolonie") == {}
    assert "Seiten" in find(member, "allianzkasse")
    assert "Seiten" not in find(guest, "allianzkasse")


def test_the_dialog_gets_only_the_hits(member_client, world):
    url = reverse("search")
    page = member_client.get(url, {"q": "eisheim"}).content.decode()
    hits = member_client.get(url, {"q": "eisheim"}, headers={"HX-Request": "true"}).content.decode()
    assert "<!DOCTYPE html>" in page and 'value="eisheim"' in page
    assert "<html" not in hits and "Eisheim" in hits and "3:42:3" in hits
    odd = member_client.get(url, {"q": "<b>%_'\""}).content.decode()
    assert "Nichts gefunden" in odd and "<b>%" not in odd
    assert "Suche nach Seiten" in member_client.get(url).content.decode()


@pytest.mark.parametrize("name", ["governments", "member_buildings", "universe_overview"])
def test_guests_get_no_link_to_the_paste_page(client, member, guest, name):
    link = f'href="{reverse("paste_new")}">'
    for user, expected in ((member, True), (guest, False)):
        client.force_login(user)
        body = client.get(reverse(name)).content.decode()
        assert "einfügen" in body and (link in body) is expected

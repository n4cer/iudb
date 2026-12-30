"""Start page and display helpers of the layout. The menu has its own tests in test_navigation.py."""

from datetime import datetime, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from core.models import SiteSettings
from core.templatetags.iudb import avatar, day_text, icon, moment, parser_label, ring, specials_text
from core.todo import ALARM, SOON, todos
from fleet.models import Attack, ForeignFleet, PlanetWatch
from ingest.services import submit
from planning.models import BuildPlan, PlanGoal, TeamGoal, TeamPart
from planning.team import Team
from scans.models import Planet
from scans.queries import best_free_planets
from techtree.models import Construction, MemberPlanet, TechItem
from tests.helpers import fixture_text
from universe.models import Reservation

pytestmark = pytest.mark.django_db


@pytest.fixture
def scans(member):
    submit(fixture_text("synthetic_geo_report_new.txt"), member)
    submit(fixture_text("synthetic_geo_two_reports.txt"), member)
    submit(fixture_text("synthetic_geo_report_inline.txt"), member)


def test_best_free_planets_by_score_without_reserved(scans, member):
    # scores: 2:100:3 262.5, 2:99:7 258.5, 2:99:1 210.5, ice planet 2:101:4 105
    rows = best_free_planets(member)
    assert [planet.coords for planet, _, _ in rows] == ["2:100:3", "2:99:7", "2:99:1", "2:101:4"]
    assert rows[0][1] == ("medium", "mittel")
    assert rows[0][2].value == pytest.approx(262.5)
    fits = {planet.coords: planet.fits_user for planet, _, _ in rows}
    assert fits == {"2:100:3": True, "2:99:7": True, "2:99:1": True, "2:101:4": False}  # 0,40 g < 0,5 g

    planet = Planet.objects.get(galaxy=2, system=100, position=3)
    Reservation.objects.create(planet=planet, user=member, expires_at=timezone.now() + timedelta(days=1))
    assert [p.coords for p, _, _ in best_free_planets(member, limit=2)] == ["2:99:7", "2:99:1"]


def test_home_shows_dashboard(member_client, scans):
    html = member_client.get(reverse("home")).content.decode()
    assert "Hallo mitglied" in html
    assert "Beste freie Planeten" in html
    assert ">2:100:3<" in html
    assert "Geologischer Sondierungsbericht" in html  # parser label instead of the key
    assert "Deine Reservierungen" not in html


def test_home_without_data(member_client):
    html = member_client.get(reverse("home")).content.decode()
    assert "Noch keine freien Planeten mit Geoscan" in html
    assert "Noch nichts eingefügt." in html


def test_planet_page_shows_resource_meters(member_client, scans):
    html = member_client.get(reverse("planet_detail", args=[2, 99, 7])).content.decode()
    assert 'class="meter iron"' in html
    assert "--v: 94" in html  # iron density 94 %
    assert 'class="orb big t-steinplanet"' in html


# --- "Was steht an?" --------------------------------------------------------------------------------


def todo_list(user):
    now = timezone.now()
    return todos(user, now, Team([user], now) if user.can_submit else None)


def test_what_is_urgent_comes_first(member, make_user):
    now, here = timezone.now(), {"galaxy": 3, "system": 42, "position": 3}
    mine = TechItem.objects.create(name="Mine", slug="mine", kind="building")
    for title, days in (("Später", 9), ("Bald", 2), ("Irgendwann", None), ("Überfällig", -1)):
        due = None if days is None else timezone.localdate() + timedelta(days=days)
        TeamPart.objects.create(goal=TeamGoal.objects.create(title=title, due=due), item=mine)
    Attack.objects.create(arrival_at=now + timedelta(hours=5), **here)
    Attack.objects.create(arrival_at=now + timedelta(hours=1), is_drill=True, **here)
    watch = PlanetWatch.objects.create(user=make_user("anderer"), observed_at=now, **here)
    ForeignFleet.objects.create(watch=watch, arrival_at=now + timedelta(hours=2), diplomacy="war")
    ForeignFleet.objects.create(watch=watch, arrival_at=now + timedelta(hours=1), diplomacy="ally")
    assert [(todo.text, todo.tone) for todo in todo_list(member)] == [
        ("Fremde Flotte im Anflug auf anderer", ALARM),
        ("Angriff auf 3:42:3", ALARM),
        ("Teamziel: Überfällig", SOON),
        ("Übung: gedachter Angriff auf 3:42:3", ""),
        ("Teamziel: Bald", ""),
        ("Teamziel: Später", ""),
        ("Teamziel: Irgendwann", ""),
    ]


def test_a_free_building_slot_names_what_the_plan_says(member):
    now = timezone.now()
    mine = TechItem.objects.create(name="Mine", slug="mine", kind="building", duration="1 Std.")
    planet = MemberPlanet.objects.create(
        user=member, game_id=1, name="Heimat", galaxy=3, system=42, position=3, slots=2, buildings_seen_at=now
    )
    assert todo_list(member) == []  # the queue is not known
    planet.queue_seen_at = now
    planet.save()
    (todo,) = todo_list(member)
    assert (todo.text, todo.detail) == ("Heimat: 2 freie Bauplätze", "In deinem Plan steht dafür nichts.")
    assert todo.url == reverse("plan_list")
    plan = BuildPlan.objects.create(user=member, name="Ausbau", is_active=True)
    PlanGoal.objects.create(plan=plan, item=mine, amount=1, planet="3:42:3")
    Construction.objects.create(planet=planet, game_id="x", name="Lager", completes_at=now + timedelta(hours=2))
    (todo,) = todo_list(member)
    assert (todo.text, todo.detail) == ("Heimat: 1 freier Bauplatz", "Laut Plan jetzt dran: Mine")
    assert todo.url == plan.get_absolute_url()
    planet.queue_seen_at = now - timedelta(days=3)
    planet.save()
    assert todo_list(member) == []  # too long ago to say anything


def test_a_free_building_slot_is_not_for_ships(member):
    """The yard builds next to the building queue; of several buildings the first one is named."""
    now = timezone.now()
    kinds = {"Scout": "ship", "Mine": "building", "Lager": "building"}
    MemberPlanet.objects.create(
        user=member, game_id=1, name="Heimat", galaxy=3, system=42, position=3, slots=3, queue_seen_at=now
    )
    plan = BuildPlan.objects.create(user=member, name="Ausbau", is_active=True)
    for order, (name, kind) in enumerate(kinds.items()):
        item = TechItem.objects.create(name=name, slug=name.lower(), kind=kind, duration="1 Std.")
        PlanGoal.objects.create(plan=plan, item=item, amount=1, planet="3:42:3", order=order)
    (todo,) = todo_list(member)
    assert (todo.text, todo.detail) == ("Heimat: 3 freie Bauplätze", "Laut Plan jetzt dran: Mine")


def test_guests_are_not_asked_for_ships(member, guest):
    SiteSettings.objects.update_or_create(pk=1, defaults={"guests_see_economy": True})
    Attack.objects.create(arrival_at=timezone.now() + timedelta(hours=5), galaxy=3, system=42, position=3)
    assert [todo.detail for todo in todo_list(member)] == ["Kannst du Schiffe zusagen?"]
    assert [todo.detail for todo in todo_list(guest)] == [""]


def test_guests_see_no_list_of_their_own(client, guest):
    TeamPart.objects.create(
        goal=TeamGoal.objects.create(title="Mine für alle"),
        item=TechItem.objects.create(name="Mine", slug="mine", kind="building"),
    )
    client.force_login(guest)
    page = client.get(reverse("home")).content.decode()
    assert "Gerade nichts." in page and "Mine für alle" not in page and "Dein Plan" not in page


# --- display helpers --------------------------------------------------------------------------------


def test_days_and_times_as_people_say_them(monkeypatch):
    now = datetime(2026, 12, 30, 10, 20, tzinfo=timezone.get_current_timezone())
    monkeypatch.setattr(timezone, "now", lambda: now)
    days = {0: "heute", 1: "morgen", 2: "Fr 01.01.", 12: "Mo 11.01.", 400: "Do 03.02.2028", -1: "Di 29.12."}
    assert {offset: day_text((now + timedelta(days=offset)).date()) for offset in days} == days
    assert moment(now + timedelta(hours=4)) == "heute 14:20"
    assert moment(now + timedelta(hours=20)) == "morgen 06:20"
    assert moment(now + timedelta(hours=60)) == "Fr 01.01."  # more would be a guess
    assert day_text(None) == moment(None) == "–"


def test_icon_avatar_and_ring_are_safe_and_readable():
    assert 'aria-hidden="true"' in icon("flag") and "#flag" in icon("flag")
    assert 'aria-label="Forschung"' in icon("flask", "Forschung")
    assert "<b>" not in avatar("<b>x")
    assert "--p: 100" in ring(250) and " full" in ring(100) and " full" not in ring(99)
    assert 'aria-label="Fortschritt 0 %"' in ring(None, "", "Fortschritt")


def test_display_filters():
    assert parser_label("geo_report") == "Geologischer Sondierungsbericht"
    assert parser_label("api_research") == "Forschung · API"
    assert parser_label("") == "nicht erkannt"
    assert parser_label("gibt_es_nicht") == "gibt_es_nicht"
    assert specials_text("Keine weiteren besonderen Eigenschaften.") == ""
    assert specials_text("Gold") == "Gold"
    assert specials_text(None) == ""

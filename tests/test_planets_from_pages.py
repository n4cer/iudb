"""Build queues and buildings per planet from copied pages (start page, buildings page)."""

from datetime import datetime, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from economy.models import PlanetStatus
from ingest.models import Paste
from ingest.parsers.build_queue import buildings_page_slots, start_page_slots
from ingest.parsers.building_info import BuildingInfoParser
from ingest.parsers.planet_status import queue_record
from ingest.services import process, submit
from planning.evaluate import evaluate
from planning.holdings import member_state
from planning.models import BuildPlan
from techtree.handlers import _order_end
from techtree.models import Construction, MemberPlanet, OwnedTech, PlanetBuilding, TechItem
from techtree.views import queue_state
from universe.visibility import sights

from .helpers import fixture_text
from .test_build_plan import HOME, build, goal, make_item, make_planet
from .test_constructions import BUILDINGS as API_BUILDINGS
from .test_constructions import QUEUE as API_QUEUE
from .test_constructions import wrapped

PHONE = "start_page_phone_2026-12-20.txt"
DESKTOP = "start_page_colony_2026-12-21.txt"
ALL = "buildings_all_2026-12-09.txt"  # with the hidden ones
ALL_SENT = timezone.make_aware(datetime(2026, 12, 9, 7, 49))  # when it was made: 13:18 minus 05:29:08
SOME = "buildings_innertext_2026-12-22.txt"  # 22 hidden

pytestmark = pytest.mark.django_db


def send(text, user, when):
    paste = Paste.objects.create(raw_text=text, submitted_by=user)
    Paste.objects.filter(pk=paste.pk).update(submitted_at=when)
    return process(Paste.objects.get(pk=paste.pk))


def local(*args):
    return timezone.make_aware(datetime(*args))


def of_kind(text, kind):
    return next(r for r in BuildingInfoParser().parse(text).records if r.kind == kind)


# --- parsers ----------------------------------------------------------------------------------------


def test_the_start_page_on_the_phone():
    home, colony = queue_record(fixture_text(PHONE)).data["planets"]
    assert (home["coords"], home["name"], home["slots"]) == ([3, 42, 3], "Homeworld", 2)
    assert home["orders"] == [
        {
            "name": "Bevölkerungszentrum",
            "waiting": False,
            "remaining_seconds": 12 * 3600 + 37 * 60 + 18,
            "clock": [10, 10],
            "date": [21, 12, None],
        }
    ]
    assert [(o["name"], o["waiting"]) for o in colony["orders"]] == [("Solarplatten", False), ("Tauchsieder MK4", True)]


def part_of_the_start_page(end="SCHIFFSBAU"):
    """What is left if somebody selects from "AUSBAUSTATUS" on, up to and including ``end``."""
    text = fixture_text(PHONE)
    start = text.index("AUSBAUSTATUS")
    return text[start : text.index(end, start) + len(end)]


def test_a_part_of_the_start_page_is_enough(member):
    text = part_of_the_start_page()
    assert "PLANETENSTATUS" not in text
    paste = send(text, member, timezone.now())
    assert (paste.parser_key, paste.status) == ("planet_status", "ok")
    assert MemberPlanet.objects.count() == 2
    names = set(Construction.objects.values_list("name", flat=True))
    assert names == {"Bevölkerungszentrum", "Solarplatten", "Tauchsieder MK4"}


def test_a_planet_that_is_cut_off_is_left_out(member):
    text = part_of_the_start_page(end="Solarplatten\nIm Bau")
    record = queue_record(text)
    assert [planet["name"] for planet in record.data["planets"]] == ["Homeworld"]
    assert not record.data["complete"] and "Kolonie" in record.warnings[0]
    # what is known of the other planet stays
    send(part_of_the_start_page(), member, timezone.now() - timedelta(minutes=5))
    send(text, member, timezone.now())
    assert Construction.objects.filter(planet__name="Kolonie").count() == 2
    assert queue_record(part_of_the_start_page(end="Bevölkerungszentrum\nIm Bau")) is None


def test_the_word_alone_is_no_start_page(member):
    assert send("AUSBAUSTATUS\nnichts weiter", member, timezone.now()).status == "unrecognized"


def test_the_start_page_on_the_desktop_has_an_entry_on_one_line():
    data = queue_record(fixture_text(DESKTOP)).data
    assert data["complete"]
    orders = [
        (o["name"], o["waiting"], o["clock"], o["remaining_seconds"]) for p in data["planets"] for o in p["orders"]
    ]
    assert orders == [
        ("kleines Stahlwerk", False, [15, 20], 10112),
        ("grosses Haus", True, [16, 20], 13712),
        ("grosse Eisenmine", False, [16, 19], 13642),
        ("Energielager", True, [19, 19], 24442),
    ]


@pytest.mark.parametrize("free", ["Bauplatz 2–Frei––", "Bauplatz 2\n–\nFrei\n–\n–"])
def test_free_slots_and_long_times_on_the_start_page(free):
    lines = f"Bauplatz 1\nWerft Im Bau\nIm Bau\nFertig um 1.1.2027, 9:05 Uhr\n1 T 02:00:00Abbruch\n×\n{free}".split(
        "\n"
    )
    slots, (order,) = start_page_slots(lines)
    assert slots == 2 and order["remaining_seconds"] == 26 * 3600
    assert (order["clock"], order["date"]) == ([9, 5], [1, 1, 2027])


def test_the_buildings_page_names_the_queue_of_the_active_planet():
    queue = of_kind(fixture_text(SOME), "build_queue").data
    (planet,) = queue["planets"]
    assert (planet["coords"], planet["name"], planet["slots"], queue["complete"]) == ([3, 42, 3], "Homeworld", 2, False)
    assert [(o["name"], o["waiting"], o["clock"]) for o in planet["orders"]] == [
        ("SpacePort", False, [16, 51]),
        ("kleines Forschungslabor", True, [20, 27]),
    ]
    free = "BAUPLATZ 01|Frei|Freier Bauplatz|BAUPLATZ 02|Im Bau|Mine|1 T 00:00:10 verbleibend|"
    free += "Fertig um 00:20 Uhr (20.12.2026)"
    slots, (order,) = buildings_page_slots(free.split("|"))
    assert (slots, order["name"], order["date"], order["remaining_seconds"]) == (2, "Mine", [20, 12, 2026], 86410)


def test_the_buildings_page_counts_what_stands_on_the_planet():
    data = of_kind(fixture_text(ALL), "planet_building_list").data
    assert data["missing"] == 0 and len(data["buildings"]) == 46
    some = of_kind(fixture_text(SOME), "planet_building_list")
    rows = {row["name"]: row for row in some.data["buildings"]}
    assert some.data["missing"] == 22 and "22 Gebäudearten" in some.warnings[0]
    assert rows["kleine Eisenmine"]["count"] == 54 and rows["kleine Eisenmine"]["level"] is None
    levels = [row for row in rows.values() if row["level"]]
    assert levels and all(row["count"] == row["level"] for row in levels)  # as in the game API


def test_folded_categories_count_as_missing():
    folded = fixture_text(SOME).replace("Ausgeblendete anzeigen (22)", "Ausgeblendete verbergen")
    assert of_kind(folded, "planet_building_list").data["missing"] == 0
    start = folded.index("⛏️ Ressourcenproduktion")
    end = folded.index("▲", start)
    after = folded.index("\n1\n▲", end)  # up to the next category
    cut = folded[: end + 1] + "\n" + folded[folded.rindex("\n", 0, after) + 1 :]
    assert of_kind(cut, "planet_building_list").data["missing"] > 0


def test_a_single_opened_building_is_no_list():
    text = fixture_text(SOME).replace("Gebäudeausbau", "")
    assert {r.kind for r in BuildingInfoParser().parse(text).records} == {"tech_item"}


# --- times ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("order", "sent", "end"),
    [
        # sent right away: to the second
        ((3 * 3600, [15, 0], None), local(2026, 12, 20, 12, 0, 20), local(2026, 12, 20, 15, 0, 20)),
        # copied two hours before it was sent
        ((3 * 3600, [15, 0], None), local(2026, 12, 20, 14, 0), local(2026, 12, 20, 15, 0)),
        ((3 * 3600, [1, 0], None), local(2026, 12, 20, 22, 30), local(2026, 12, 21, 1, 0)),
        # the page leaves out the year
        ((None, [10, 10], [2, 1, None]), local(2026, 12, 30, 12, 0), local(2027, 1, 2, 10, 10)),
        ((None, [10, 10], [30, 12, None]), local(2027, 1, 2, 12, 0), local(2026, 12, 30, 10, 10)),
        ((60, None, None), local(2026, 12, 20, 12, 0), local(2026, 12, 20, 12, 1)),
        ((None, None, None), local(2026, 12, 20, 12, 0), None),
        ((60, [25, 0], None), local(2026, 12, 20, 12, 0), local(2026, 12, 20, 12, 1)),
        # a device one hour further east: sent right away, and 20 minutes later
        ((3 * 3600, [16, 0], None), local(2026, 12, 20, 12, 0, 20), local(2026, 12, 20, 15, 0, 20)),
        ((3 * 3600, [16, 0], None), local(2026, 12, 20, 12, 20), local(2026, 12, 20, 15, 0)),
        ((3 * 3600, [0, 30], [21, 12, 2026]), local(2026, 12, 20, 20, 30), local(2026, 12, 20, 23, 30)),
    ],
)
def test_the_end_of_an_order(order, sent, end):
    left, clock, date = order
    assert _order_end({"remaining_seconds": left, "clock": clock, "date": date}, sent) == end


# --- storing ----------------------------------------------------------------------------------------


def test_the_start_page_fills_the_queues(member, member_client):
    when = local(2026, 12, 20, 21, 33, 28)
    send(fixture_text(PHONE), member, when)
    home, colony = MemberPlanet.objects.order_by("system")
    assert (home.coords, home.game_id, home.name, home.slots) == ("3:42:3", None, "Homeworld", 2)
    running, waiting = colony.constructions.all()
    assert (running.name, running.started_at) == ("Solarplatten", None)
    assert running.completes_at == local(2026, 12, 20, 22, 25)
    assert (waiting.started_at, waiting.completes_at) == (running.completes_at, local(2026, 12, 21, 2, 25))
    assert "Tauchsieder MK4" in member_client.get(reverse("member_constructions")).content.decode()
    assert member_client.get(reverse("planet_detail", args=[3, 42, 3])).status_code in (200, 404)


def test_planets_the_start_page_leaves_out_build_nothing(member):
    now = timezone.now()
    idle = make_planet(member, {}, coords=(3, 50, 1), game_id=9, name="Ruhig")
    build(idle, make_item("Mine"), hours=5)
    MemberPlanet.objects.update(queue_seen_at=now - timedelta(hours=1))
    cut = fixture_text(PHONE).split("SCHIFFSBAU")[0]  # the end of the block is missing: may be cut off
    send(cut, member, now)
    assert idle.constructions.count() == 1
    send(fixture_text(PHONE), member, now)
    assert idle.constructions.count() == 0


def test_an_older_page_changes_nothing(member):
    now = timezone.now()
    older = send(fixture_text(PHONE), member, now - timedelta(hours=2))
    send(fixture_text(DESKTOP), member, now)
    names = set(Construction.objects.values_list("name", flat=True))
    assert "Energielager" in names
    process(older)
    assert set(Construction.objects.values_list("name", flat=True)) == names


def test_details_from_the_game_api_stay(member):
    send(fixture_text(API_QUEUE), member, timezone.now() - timedelta(minutes=5))
    planet = MemberPlanet.objects.get(game_id=27)
    known = planet.constructions.first()
    ends = timezone.localtime(known.completes_at)
    page = (
        f"AUSBAUSTATUS\n3-42-3 · Homeworld\nBauplatz 1\n{known.name}\nIm Bau\n"
        f"Fertig um {ends:%d.%m.%Y}, {ends:%H:%M} Uhr\nBauplatz 2\n–\nFrei\nSCHIFFSBAU\n"
    )
    send(page + fixture_text(PHONE).replace("AUSBAUSTATUS", ""), member, timezone.now())
    (entry,) = planet.constructions.all()
    assert entry.order_id == known.order_id and entry.completes_at == known.completes_at and entry.level == known.level
    assert MemberPlanet.objects.count() == 2


def test_the_game_api_adopts_a_planet_known_from_copies(member):
    now = timezone.now()
    send(fixture_text(SOME), member, now - timedelta(hours=1))
    copied = MemberPlanet.objects.get()
    assert copied.game_id is None and copied.buildings_hidden == 22
    send(fixture_text(API_QUEUE), member, now)
    copied.refresh_from_db()
    assert copied.game_id == 27 and MemberPlanet.objects.count() == 2
    send(wrapped(API_BUILDINGS, "/planet-buildings?planetId=27"), member, now)
    copied.refresh_from_db()
    assert copied.buildings_hidden == 0 and copied.buildings.count() == 36


def test_a_planet_known_by_id_and_by_copy_becomes_one(member):
    now = ALL_SENT + timedelta(hours=1)  # its queue depends on the time of day
    send(wrapped(API_BUILDINGS, "/planet-buildings?planetId=27"), member, now - timedelta(hours=2))  # no coordinates
    send(fixture_text(ALL), member, now - timedelta(hours=1))
    assert MemberPlanet.objects.count() == 2
    newer = PlanetBuilding.objects.get(planet__game_id=None, name="kleine Eisenmine").count
    send(fixture_text(API_QUEUE), member, now)
    planet = MemberPlanet.objects.get(game_id=27)
    assert MemberPlanet.objects.filter(galaxy=3, system=42, position=3).count() == 1
    assert planet.buildings.get(name="kleine Eisenmine").count == newer
    assert list(planet.constructions.values_list("name", flat=True)) == ["Tauchsieder MK4", "Mondbergwerk"]


def test_a_copy_without_the_hidden_ones_keeps_what_is_known(member):
    now = timezone.now()
    send(fixture_text(ALL), member, now - timedelta(hours=1))
    planet = MemberPlanet.objects.get()
    assert planet.buildings_hidden == 0
    crate = planet.buildings.get(name="Hilfskiste Eisen")
    send(fixture_text(SOME), member, now)
    planet.refresh_from_db()
    assert planet.buildings.get(name="Hilfskiste Eisen").count == crate.count  # hidden now
    assert planet.buildings.get(name="kleine Eisenmine").count == 54


def test_a_page_without_coordinates_is_matched_by_name(member):
    text = fixture_text(SOME).replace("[3:42:3] Homeworld", "")
    paste = submit(text, member).paste
    assert MemberPlanet.objects.count() == 0
    assert any("Planet nicht erkannt" in entry["message"] for entry in paste.result)
    make_planet(member, {}, name="Homeworld")
    process(paste)
    assert MemberPlanet.objects.get().slots == 2


def test_nobody_submitted_it():
    submit(fixture_text(SOME), None)
    submit(fixture_text(PHONE), None)
    assert not MemberPlanet.objects.exists()


# --- pages of another member's account --------------------------------------------------------------


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user("Kollege", password="x")


OWN_BUILDINGS = "/planet-buildings?planetId=27"


@pytest.mark.parametrize(
    "page",
    [
        lambda: wrapped(API_BUILDINGS, OWN_BUILDINGS),
        lambda: fixture_text(API_QUEUE),
        lambda: fixture_text(PHONE),
        lambda: fixture_text(ALL),
    ],
    ids=["api buildings", "api queue", "copied start page", "copied buildings"],
)
def test_the_planets_of_another_member_are_not_taken(member, other, page):
    now = timezone.now()
    send(fixture_text(API_QUEUE), other, now - timedelta(hours=2))
    own = make_planet(member, {}, coords=(3, 50, 1), game_id=9)
    build(own, make_item("Mine"), hours=5)
    paste = send(page(), member, now)
    assert any("anderen Mitglied" in entry["message"] for entry in paste.result)
    assert list(MemberPlanet.objects.filter(user=member)) == [own]
    assert own.constructions.count() == 1  # the list of the other account does not empty the own queue
    assert MemberPlanet.objects.filter(user=other).count() == 2


def test_a_planet_that_changed_hands_comes_with_the_own_list(member, other):
    now = timezone.now()
    make_planet(other, {}, coords=(3, 41, 8), game_id=136)
    make_planet(member, {}, coords=(3, 42, 3), game_id=27)
    send(fixture_text(API_QUEUE), member, now)
    assert MemberPlanet.objects.filter(user=member, game_id=136).exists()


def test_only_certain_owners_count(member, other):
    now = timezone.now()
    send(wrapped(API_BUILDINGS, OWN_BUILDINGS), other, now - timedelta(hours=2))  # one page, no coordinates
    send(fixture_text(API_QUEUE), member, now - timedelta(hours=1))
    assert MemberPlanet.objects.filter(user=member).count() == 2
    MemberPlanet.objects.filter(user=member).delete()
    make_planet(other, {}, coords=(3, 41, 8), game_id=136)
    other.is_active = False
    other.save()
    send(fixture_text(API_QUEUE), member, now)
    assert MemberPlanet.objects.filter(user=member).count() == 2


# --- planning and visibility ------------------------------------------------------------------------


def test_the_plan_counts_with_copied_pages(member):
    send(fixture_text(ALL), member, ALL_SENT)
    mine = TechItem.objects.get(name="kleine Eisenmine")
    have = member_state(member, ALL_SENT).have
    count = PlanetBuilding.objects.get(item=mine).count
    assert have.at[HOME][mine.pk] == have.counts[mine.pk] == count
    steel = TechItem.objects.get(name="kleines Stahlwerk")
    assert have.running[HOME][steel.pk] == 1


def test_hidden_buildings_do_not_become_steps_if_the_member_owns_them(member):
    lab, hall = make_item("Labor"), make_item("Halle")
    yard = make_item("Werft", requires=[lab, hall])
    planet = make_planet(member, {})
    plan = BuildPlan.objects.create(user=member, name="Werft", is_active=True)
    goal(plan, yard, 1, HOME)
    OwnedTech.objects.create(user=member, item=lab)
    MemberPlanet.objects.update(buildings_hidden=3)
    (state,) = evaluate(plan, timezone.now()).goals
    assert [step.item.name for step in state.prerequisites] == ["Halle"]
    assert any("3 Gebäudearten" in note for note in state.notes)
    MemberPlanet.objects.filter(pk=planet.pk).update(buildings_hidden=0)
    (state,) = evaluate(plan, timezone.now()).goals
    assert len(state.prerequisites) == 2 and not state.notes
    assert member_state(member, timezone.now()).yard_slots == {}


def test_pages_say_when_buildings_are_missing(member, member_client):
    submit(fixture_text(SOME), member)
    assert "22 Arten fehlen" in member_client.get(reverse("member_buildings")).content.decode()
    assert not any(sight.buildings_known for sight in sights())


# --- pages that name no planet, and buildings finished since the last list --------------------------

SENT = local(2026, 12, 22, 10, 47)  # when the copy SOME was made: 16:51 minus 06:04:39


def without_planet(mines=54):
    """The buildings page as the phone layout gives it, with another number of mines."""
    text = fixture_text(SOME)
    head, tail = text[text.index("PLANETENSTATUS") :].split("kleine Eisenmine", 1)
    assert "54" in tail[:80]
    return head + "kleine Eisenmine" + tail.replace("54", str(mines), 1)


def mines(planet):
    return planet.buildings.get(name="kleine Eisenmine").count


def colony_status(user, **rates):
    PlanetStatus.objects.create(
        paste=Paste.objects.create(raw_text="Kolonie", submitted_by=user),
        user=user,
        galaxy=3,
        system=50,
        position=1,
        planet_name="Kolonie",
        seen_at=SENT - timedelta(hours=1),
        is_latest=True,
        resources={
            **{key: {"per_hour": rate} for key, rate in rates.items()},
            "chemie": {"per_hour": 185, "storage": 45000},
            "eis": {"storage": 5000},
            "energie": {"storage": 45000},
        },
    )


def test_a_page_without_a_planet_is_matched_by_production(member):
    """A member with two planets: the sidebar names none, its production fits one of them."""
    send(fixture_text(SOME), member, SENT - timedelta(hours=2))
    colony_status(member, eisen=208.9, stahl=26.3)
    paste = send(without_planet(mines=57), member, SENT)
    planet = MemberPlanet.objects.get()
    assert (planet.coords, planet.name, planet.buildings_seen_at) == ("3:42:3", "Homeworld", SENT)
    assert mines(planet) == 57 and planet.queue_seen_at == SENT
    assert any("über Produktion und Lager" in entry["message"] for entry in paste.result)


def test_two_planets_with_the_same_production_are_not_guessed(member):
    send(fixture_text(SOME), member, SENT - timedelta(hours=2))
    colony_status(member, eisen=490, stahl=320)
    paste = send(without_planet(mines=57), member, SENT)
    assert mines(MemberPlanet.objects.get()) == 54
    assert sum("nicht erkannt" in entry["message"] for entry in paste.result) == 3


def test_planets_without_production_are_not_matched(member):
    send(fixture_text(SOME), member, SENT - timedelta(hours=2))
    PlanetStatus.objects.update(resources={"eisen": {"per_hour": 0}, "stahl": {"per_hour": 0}})
    colony_status(member, eisen=1, stahl=1)
    send(without_planet(mines=57), member, SENT)
    assert mines(MemberPlanet.objects.get()) == 54


def test_a_finished_building_counts_after_the_next_queue(member):
    """The start page sent after a building is done no longer shows it, and has no counts."""
    now = timezone.now()
    lab = make_item("Großes Forschungslabor")
    planet = make_planet(member, {lab: 8}, seen=now - timedelta(hours=10))
    build(planet, lab, hours=-2)
    build(planet, lab, hours=4)  # no longer in the queue below: cancelled
    page = send(fixture_text(PHONE), member, now)
    process(page)  # a reparse counts nothing twice
    assert member_state(member, now).have.at[HOME][lab.pk] == 9
    plan = BuildPlan.objects.create(user=member, name="Labore", is_active=True)
    goal(plan, lab, 30, HOME)
    assert evaluate(plan, now).goals[0].missing == 21
    # a newer building list has it in its count
    MemberPlanet.objects.filter(pk=planet.pk).update(buildings_seen_at=now - timedelta(hours=1))
    assert member_state(member, now).have.at[HOME][lab.pk] == 8


def test_kept_orders_are_not_on_the_page_of_the_queues(member):
    now = timezone.now()
    lab = make_item("Großes Forschungslabor")
    planet = make_planet(member, {lab: 8}, seen=now - timedelta(hours=10))
    build(planet, lab, hours=-2)
    send(fixture_text(PHONE), member, now)
    planet = MemberPlanet.objects.get(pk=planet.pk)
    assert planet.constructions.filter(item=lab).exists()
    assert lab.name not in [entry.name for entry in queue_state(planet, now)["finished"]]

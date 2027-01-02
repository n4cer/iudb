"""What new buildings bring on a planet: density, government and research bonuses. The numbers of the first tests
are those the game showed on 2027-01-02."""

import json
from datetime import timedelta
from pathlib import Path

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from economy.models import PlanetStatus
from ingest.models import Paste
from ingest.parsers.api_json import ApiBuildingsParser
from planning.catalog import Catalog
from planning.holdings import member_state, member_states
from planning.production import Bonus, Yields, bonus_of, lab_points
from scans.models import GeoScan, Planet
from techtree.effects import effects_of
from techtree.models import Government, MemberGovernment, MemberResearch, OwnedTech, TechItem

from .test_build_plan import HOME, build, goal, make_item, make_planet
from .test_forecast import COLONY, forecast_of, plan, runs, stock, suggestions  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db

DIKTATUR = ["+10 % Rohstoffproduktion", "+5 % Umwandlungsproduktion"]
DEMOKRATIE = ["+15 % Forschungspunkte pro Stunde", "−10 % Bauzeit für Forschungsgebäude"]


def brings(text, density=None, bonus=None, name="Mine"):
    item = TechItem(pk=1, name=name, kind="building")
    yields = Yields(bonus or Bonus(), {HOME: density or {}})
    return {key: round(amount, 2) for key, amount in yields.per_hour(item, effects_of(text), HOME).items()}


def govern(user, key, effects):
    government = Government.objects.create(key=key, name=key.capitalize(), effects=effects)
    MemberGovernment.objects.create(user=user, government=government, observed_at=timezone.now())


def geology(**values):
    return {f"{name}_density": {"initial": 100, "current": value} for name, value in values.items()}


def test_government_effects():
    assert bonus_of(DIKTATUR) == Bonus(raw=1.1, converted=1.05)
    assert bonus_of(DEMOKRATIE) == Bonus(research=1.15)
    assert bonus_of(["+50 % Handelslagerkapazität", "−10 % Schiffsbauzeit"]) == bonus_of(None) == Bonus()


def test_production_has_the_density_and_the_bonus_but_upkeep_has_not():
    diktatur = bonus_of(DIKTATUR)
    assert brings(["+180 Chemie"], {"chemie": 2.256}, diktatur) == {"chemie": 446.69}
    assert brings(["+20 Eis"], {"eis": 0.3599}, diktatur) == {"eis": 7.92}
    assert brings(["+20 Energie", "−1 Chemie/h"], {"chemie": 2}, diktatur) == {"energie": 20, "chemie": -1}
    moon = ["+40 Eisen", "+22,32 Eis"]
    assert brings(moon, {"eisen": 1.3, "eis": 0.86}, diktatur, "Mondbergwerk") == {"eisen": 57.2, "eis": 22.32}
    conversion = Yields(diktatur).conversion(effects_of(["stahl kapazitaet: 20"]))
    assert conversion == {"stahl": 21, "eisen": -42, "energie": -10.5}


def test_a_mine_brings_more_on_a_dense_planet(plan, member):  # noqa: F811
    mine = make_item("Mine", costs={"Stahl": 10}, duration="1 Std.", effects=["+100 Eisen"])
    yard = make_item("Werft", costs={"Eisen": 1000}, duration="1 Std.")
    make_planet(member, {})
    make_planet(member, {}, (3, 42, 5), 2, name="Kolonie")
    stock(member, eisen=(0, 10), stahl=(100, 0))
    colony = stock(member, position=5, eisen=(0, 0))
    goal(plan, mine, 1, COLONY)
    goal(plan, yard, 1, HOME)
    assert runs(forecast_of(plan))[-1][2] == 10  # 10 in the first hour, then 110 per hour
    PlanetStatus.objects.filter(pk=colony.pk).update(geology=geology(iron=190))
    assert runs(forecast_of(plan))[-1][2] == 5.95  # 200 per hour
    govern(member, "diktatur", DIKTATUR)
    assert runs(forecast_of(plan))[-1][2] == 5.52  # 219


def test_where_the_densities_come_from(member, make_user):
    other = make_user("anderer")
    make_planet(member, {})
    now = timezone.now()
    newest = stock(member, eisen=(0, 1))
    assert member_state(member, now).yields.density == {}

    planet = Planet.objects.create(galaxy=3, system=42, position=3)
    scan = GeoScan.objects.create(
        planet=planet, reported_at=now, iron_density=120, paste=Paste.objects.create(raw_text="Scan")
    )
    Planet.objects.filter(pk=planet.pk).update(latest_geoscan=scan)
    assert member_state(member, now).yields.density == {HOME: {"eisen": 1.2}}

    def older(user, hours, **values):
        status = stock(user, seen=now - timedelta(hours=hours))
        PlanetStatus.objects.filter(pk=status.pk).update(is_latest=False, fp_planet_per_hour=0, geology=values)

    older(other, 1, **geology(iron=50))  # of somebody else
    older(member, 9, **geology(iron=130, ice=99))
    older(member, 5, **geology(iron=130, ice=98))
    assert member_state(member, now).yields.density == {HOME: {"eisen": 1.3, "eis": 0.98}}
    PlanetStatus.objects.filter(pk=newest.pk).update(geology=geology(iron=130, ice=97))
    assert member_state(member, now).yields.density == {HOME: {"eisen": 1.3, "eis": 0.97}}


def test_more_members_need_no_more_queries(make_user, django_assert_num_queries):
    users = [make_user(f"m{n}") for n in range(4)]
    for user in users:
        stock(user, eisen=(0, 1))
    with CaptureQueriesContext(
        connection,
    ) as one:
        member_states(users[:1], timezone.now())
    with django_assert_num_queries(len(one)):
        member_states(users, timezone.now())


def lab(name="Labor", points=50):
    return make_item(name, duration="1 Std.", effects=[f"+{points} Forschungspunkte"])


def test_a_lab_brings_what_the_bonuses_make_of_it(plan, member):  # noqa: F811
    """64,07 points for a lab of 50 under Diktatur and 73,68 under Demokratie."""
    bonuses = {"Internet": ("research", 5), "Universität": ("building", 8), "Supercomputer": ("building", 13)}
    items = {n: make_item(n, kind, effects=[f"forschung prozent: {share}"]) for n, (kind, share) in bonuses.items()}
    make_planet(member, {items["Universität"]: 1, items["Supercomputer"]: 1})
    OwnedTech.objects.create(user=member, item=items["Internet"])
    stock(member, rate=100)
    goal(plan, lab(), 1, HOME)
    goal(plan, make_item("Antrieb", "research", fp=1000))

    def rate():
        end = next(run.end for run in forecast_of(plan).runs if run.step.title == "Antrieb")
        return round((1000 - 100) / (end - 1) - 100, 2)  # 100 points in the first hour, then the lab as well

    assert rate() == 64.07
    govern(member, "demokratie", DEMOKRATIE)
    assert rate() == 73.68


@pytest.mark.parametrize("lab_first", [True, False])
def test_a_new_bonus_raises_all_points(plan, member, lab_first):  # noqa: F811
    computer = make_item("Supercomputer", duration="1 Std.", effects=["forschung prozent: 10"])
    make_planet(member, {})
    stock(member, rate=100)
    for item in (lab(), computer) if lab_first else (computer, lab()):
        goal(plan, item, 1, HOME)
    goal(plan, make_item("Antrieb", "research", fp=1000))
    end = next(run.end for run in forecast_of(plan).runs if run.step.title == "Antrieb")
    # (100 + 50) × 1.1 = 165 per hour after both, whichever comes first
    assert end == pytest.approx(2 + (1000 - 100 - (150 if lab_first else 110)) / 165)


def test_a_bonus_building_only_raises_its_planet(plan, member):  # noqa: F811
    computer = make_item("Supercomputer", duration="1 Std.", effects=["forschung prozent: 10"])
    make_planet(member, {})
    make_planet(member, {}, (3, 42, 5), 2, name="Kolonie")
    for position, points in ((3, 80), (5, 20)):
        status = stock(member, rate=100, position=position)
        PlanetStatus.objects.filter(pk=status.pk).update(fp_planet_per_hour=points)
    goal(plan, computer, 1, COLONY)
    goal(plan, make_item("Antrieb", "research", fp=1000))
    end = next(run.end for run in forecast_of(plan).runs if run.step.title == "Antrieb")
    assert end == pytest.approx(1 + 900 / 102)


def test_mines_are_suggested_where_they_bring_the_most(plan, member):  # noqa: F811
    make_item("Mine", costs={"Stahl": 1}, duration="1 Std.", effects=["+20 Eisen"])
    make_planet(member, {})
    make_planet(member, {}, (3, 42, 5), 2, name="Kolonie")
    stock(member, eisen=(0, 10), stahl=(100, 0))
    colony = stock(member, position=5, eisen=(0, 0))
    PlanetStatus.objects.filter(pk=colony.pk).update(geology=geology(iron=170))
    goal(plan, make_item("Werft", costs={"Eisen": 5000}, duration="1 Std."), 1, HOME)
    assert "Mine auf Kolonie" in suggestions(plan)["add"].text


def test_bonuses_in_the_catalog():
    library = make_item("Bibokomplex", effects=["forschung prozent global: 11"])
    internet = make_item("Internet", "research", effects=["forschung prozent: 5"])
    university = make_item("Universität", effects=["forschung prozent: 8"])
    assert Catalog().research_bonuses == {
        library.pk: (0.11, True),
        internet.pk: (0.05, True),
        university.pk: (0.08, False),
    }


# --- what is under construction ---------------------------------------------------------------------


def research_end(plan, title="Antrieb"):  # noqa: F811
    return next(run.end for run in forecast_of(plan).runs if run.step.title == title)


def test_a_mine_under_construction_raises_the_production(plan, member):  # noqa: F811
    mine = make_item("Mine", duration="1 Std.", effects=["+100 Eisen", "−10 Energie/h"])
    planet = make_planet(member, {})
    stock(member, eisen=(0, 10), energie=(500, 50))
    goal(plan, make_item("Werft", costs={"Eisen": 1000}, duration="1 Std."), 1, HOME)
    assert runs(forecast_of(plan))[-1][2] == 100
    build(planet, mine, hours=1)
    assert runs(forecast_of(plan))[-1][2] == 10  # 10 in the first hour, then 110 per hour


@pytest.mark.parametrize(("seen", "start"), [(3, 9.09), (1, 100)])
def test_a_mine_finished_since_the_last_page_counts_at_once(plan, member, seen, start):  # noqa: F811
    """It ended two hours ago: a page sent before that does not have it, a later one does."""
    mine = make_item("Mine", duration="1 Std.", effects=["+100 Eisen"])
    planet = make_planet(member, {})
    build(planet, mine, hours=-2)
    stock(member, seen=timezone.now() - timedelta(hours=seen), eisen=(-10 * seen, 10))
    goal(plan, make_item("Werft", costs={"Eisen": 1000}, duration="1 Std."), 1, HOME)
    assert runs(forecast_of(plan))[-1][2] == start


def test_a_lab_and_a_bonus_under_construction(plan, member):  # noqa: F811
    planet = make_planet(member, {})
    stock(member, rate=100)
    goal(plan, make_item("Antrieb", "research", fp=1000))
    build(planet, lab(), hours=1)
    assert research_end(plan) == pytest.approx(1 + 900 / 150, abs=0.01)
    build(planet, make_item("Supercomputer", effects=["forschung prozent: 10"]), hours=2)
    assert research_end(plan) == pytest.approx(2 + 750 / 165, abs=0.01)


def test_a_running_research_with_a_bonus(plan, member):  # noqa: F811
    planet = make_planet(member, {})
    stock(member, rate=100)
    now = timezone.now()
    internet = make_item("Internet", "research", fp=500, effects=["forschung prozent: 5"])
    MemberResearch.objects.create(
        user=member, item=internet, name="Internet", completes_at=now + timedelta(hours=4), observed_at=now
    )
    goal(plan, make_item("Antrieb", "research", fp=1050))
    assert research_end(plan) == pytest.approx(4 + 10, abs=0.01)
    build(planet, lab(), hours=2)  # the last 200 points of Internet at 150 per hour
    assert research_end(plan) == pytest.approx(2 + 200 / 150 + 1050 / 157.5, abs=0.01)


# --- the falling yield of laboratories --------------------------------------------------------------


@pytest.mark.parametrize("name", ["api_buildings_2026-12-10", "api_buildings_alternatives_2026-12-22"])
def test_labs_bring_what_the_game_says(name):
    text = (Path(__file__).parent / "fixtures" / f"{name}.json").read_text(encoding="utf-8")
    previews = {b["id"]: b["researchPreview"] for b in json.loads(text)["buildings"] if b.get("researchPreview")}
    records = {r.data["game_id"]: r.data for r in ApiBuildingsParser().parse(text).records}
    assert previews
    for game_id, preview in previews.items():
        item = TechItem(name=game_id, attributes=records[game_id]["attributes"])
        effects = effects_of(records[game_id]["effects"])
        for entry in preview["upcomingLabs"]:
            assert lab_points(item, effects, entry["globalBaseBefore"]) == entry["baseProduction"]
        assert bool(item.attributes.get("research_tiers")) == bool(preview["tiers"])


def small_lab():
    return make_item(
        "Kleines Labor",
        duration="1 Std.",
        effects=["+25 Forschungspunkte"],
        attributes={"research_tiers": [[0, 25], [500, 15], [900, 10]]},
    )


def test_more_labs_bring_less(plan, member):  # noqa: F811
    """The thresholds count the points of all planets without bonuses: 585 with a bonus of 30 % are 450."""
    bonus = make_item("Universität", effects=["forschung prozent: 30"])
    planet = make_planet(member, {bonus: 1})
    stock(member, rate=585)
    small = small_lab()
    goal(plan, make_item("Antrieb", "research", fp=10000))
    for _ in range(3):
        build(planet, small, hours=0.001)
    # 450 + 25 + 25 + 15
    assert research_end(plan) == pytest.approx(10000 / (515 * 1.3), abs=0.01)


def test_the_lab_that_brings_the_most_now_is_suggested(plan, member):  # noqa: F811
    small_lab()
    make_item("Großes Labor", duration="1 Std.", effects=["+12 Forschungspunkte"])
    make_planet(member, {})
    status = stock(member, rate=400)
    goal(plan, make_item("Antrieb", "research", fp=100000))
    assert "Kleines Labor" in suggestions(plan)["add"].text
    PlanetStatus.objects.filter(pk=status.pk).update(fp_per_hour=1000)
    assert "Großes Labor" in suggestions(plan)["add"].text

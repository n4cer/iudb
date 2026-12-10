"""JSON responses of the game API (unofficial), copied from the browser on 2026-12-10."""

import pytest

from ingest.parsers.api_json import ApiBuildingsParser, ApiRankingParser, ApiResearchParser
from ingest.parsers.base import detect
from ingest.services import process, submit
from techtree.models import OwnedTech, Requirement, TechItem
from tests.helpers import fixture_text
from universe.models import Alliance, Player, PlayerScore

RESEARCH = "api_research_2026-12-10.json"
BUILDINGS = "api_buildings_2026-12-10.json"
RANKING = "api_ranking_2026-12-10.json"


@pytest.mark.parametrize(
    ("name", "key"), [(RESEARCH, "api_research"), (BUILDINGS, "api_buildings"), (RANKING, "api_ranking")]
)
def test_detects_api_json(name, key):
    assert detect(fixture_text(name)).key == key


@pytest.mark.parametrize("text", ["{kein json", '{"foo": 1}', "[1, 2]", "Rangliste\nRang\tSpieler"])
def test_api_parsers_ignore_other_texts(text):
    for parser in (ApiResearchParser(), ApiBuildingsParser(), ApiRankingParser()):
        assert parser.recognize(text) == 0.0


def test_research_json_parse():
    result = ApiResearchParser().parse(fixture_text(RESEARCH))
    assert len(result.records) == 259
    assert "Inoffizieller API-Import" in result.warnings[0]
    by_name = {r.data["name"]: r.data for r in result.records}
    kis = by_name["KIS-01 (Systemkolonieschiff)"]
    assert kis["game_id"] == "kis_01_systemkolonieschiff"
    assert kis["category"] == "Prototypen"
    assert kis["fp"] == 40000
    assert kis["costs"]["chemische elemente"] == 22500
    assert kis["requires"] == [
        {"name": "Eistransport", "level": None, "kind": "research", "game_id": "eistransport"},
        {
            "name": "Kolonie auf felsigen Planeten",
            "level": None,
            "kind": "research",
            "game_id": "kolonie_felsige_planeten",
        },
    ]
    assert {"name": "kis 01 systemkolonieschiff", "level": None, "kind": "ship", "game_id": kis["game_id"]} in kis[
        "enables"
    ]
    porn = by_name["Wo finde ich die besten Pornoseiten?"]
    assert porn["effects"] == ["bevoelkerungswachstum prozent: -5"]
    assert {"name": "universitaet", "level": None, "kind": "building", "game_id": "universitaet"} in porn["requires"]
    astro = by_name["Astronomie"]
    assert {"name": "Sternwarte", "level": None, "kind": "building", "game_id": "sternwarte"} in astro["enables"]
    # player status only as the submitter's mark; other players' data is dropped
    assert sum(r.data["owned"] for r in result.records) == 24
    assert all("first_researched" not in r.data["attributes"] for r in result.records)


def test_buildings_json_parse():
    result = ApiBuildingsParser().parse(fixture_text(BUILDINGS))
    assert len(result.records) == 144
    by_name = {r.data["name"]: r.data for r in result.records}
    mine = by_name["kleine Eisenmine"]
    assert mine["costs"] == {"Eisen": 100, "Stahl": 50, "Energie": 50}
    assert mine["effects"] == ["+20 Eisen", "Betriebskosten: −1 Energie/h"]
    assert mine["duration"] == "3 Std."
    assert mine["attributes"]["workers"] == 10
    assert mine["owned"] is True
    uni = by_name["Universität"]
    assert uni["attributes"]["limit"] == 1
    assert uni["effects"] == ["forschung prozent: 8", "Betriebskosten: −100 Energie/h"]
    assert uni["requires"] == [{"name": "computer", "level": None, "kind": "research", "game_id": "computer"}]
    bunker = by_name["Bevölkerungsbunker"]
    assert bunker["attributes"]["max_level"] == 6
    assert bunker["attributes"]["levels"][1] == {
        "Stufe": 2,
        "eisen": 5744,
        "stahl": 2298,
        "chemische elemente": 2298,
        "+ bevoelkerungs bunkerkapazitaet": 1000,
    }
    assert by_name["Hilfskiste Eisen"]["duration"] == "5 Minuten"
    assert by_name["Hilfskiste Eisen"]["attributes"]["free"] is True
    assert by_name["Abbaugerät Eisen"]["attributes"]["notes"][0].startswith("+1659.37 Eisenförd")
    # building requirements are resolved by name within the same response
    complex_ = by_name["Asteroidenminen"]
    assert {"name": "Kontrollzentrum mit Startrampe", "level": None, "kind": "building"}.items() <= next(
        r for r in complex_["requires"] if r["kind"] == "building"
    ).items()


def test_ranking_json_parse():
    result = ApiRankingParser().parse(fixture_text(RANKING))
    players = [r for r in result.records if r.kind == "player_ranking"]
    assert [r.data["category"] for r in players] == ["total", "building", "research"]
    total = players[0].data["players"]
    assert len(total) == 118
    assert total[0] == {"rank": 1, "name": "Spieler001", "tag": "ALD", "alliance_rank": "hp", "points": 4644}
    assert [p["name"] for p in total if p.get("is_self")] == ["Spieler021"]
    alliances = [r for r in result.records if r.kind == "alliance_ranking"]
    assert len(alliances) == 1
    assert alliances[0].data["alliances"][0] == {
        "rank": 1,
        "tag": "ALA",
        "name": "Allianz A",
        "members": 45,
        "points": 47429,
        "avg_points": 1054,
    }


@pytest.mark.django_db
@pytest.mark.parametrize("order", [(RESEARCH, BUILDINGS), (BUILDINGS, RESEARCH)])
def test_api_import_builds_tech_tree(member, order):
    for name in order:
        assert submit(fixture_text(name), member).paste.status == "ok"

    # every research once, whatever came first; game ids are resolved to display names
    assert TechItem.objects.filter(kind="research").count() == 259
    assert TechItem.objects.filter(kind="building", is_placeholder=False).count() == 144
    colony = TechItem.objects.get(game_id="kolonie_felsige_planeten")
    assert colony.name == "Kolonie auf felsigen Planeten"
    assert colony.slug == "kolonie-auf-felsigen-planeten"
    assert not colony.is_placeholder
    uni = TechItem.objects.get(game_id="universitaet", kind="building")
    assert [r.requires.name for r in uni.requirements.filter(origin=uni)] == ["Computer"]
    assert uni.attributes["notes"] == ["Gebäudegruppe als Voraussetzung: kleines Forschungslabor"]
    # same name as research and as building: two items
    assert set(TechItem.objects.filter(name="Biosphären").values_list("kind", flat=True)) == {"research", "building"}
    assert uni.attributes["api_import"] is True
    owned = OwnedTech.objects.filter(user=member)
    assert owned.filter(item__kind="research").count() == 24
    assert owned.filter(item__name="kleine Eisenmine").exists()


@pytest.mark.django_db
def test_api_import_is_idempotent(member):
    research = submit(fixture_text(RESEARCH), member).paste
    buildings = submit(fixture_text(BUILDINGS), member).paste
    counts = (TechItem.objects.count(), Requirement.objects.count(), OwnedTech.objects.count())
    process(research)
    process(buildings)
    assert (TechItem.objects.count(), Requirement.objects.count(), OwnedTech.objects.count()) == counts
    assert {entry["status"] for entry in research.result} == {"unchanged"}


@pytest.mark.django_db
def test_api_import_merges_id_placeholder_into_named_item(member):
    named = TechItem.objects.create(name="Kolonie auf felsigen Planeten", slug="kolonie-auf-felsigen-planeten")
    placeholder = TechItem.get_or_placeholder("kolonie felsige planeten", "research", "kolonie_felsige_planeten")
    other = TechItem.objects.create(name="Andere Seite", slug="andere-seite")
    Requirement.objects.create(item=other, requires=placeholder, origin=other)

    submit(fixture_text(RESEARCH), member)

    assert not TechItem.objects.filter(pk=placeholder.pk).exists()
    named.refresh_from_db()
    assert named.game_id == "kolonie_felsige_planeten"
    assert Requirement.objects.filter(item=other, requires=named).exists()


@pytest.mark.django_db
def test_text_paste_after_api_import_keeps_items_and_clears_flag(member):
    submit(fixture_text(RESEARCH), member)
    submit(fixture_text("research_dialog_2026-12-09.txt"), member)
    item = TechItem.objects.get(name="Wo finde ich die besten Pornoseiten?")
    assert item.game_id == "beste_pornoseiten"
    assert "api_import" not in item.attributes
    assert TechItem.objects.filter(kind="research").count() == 259


@pytest.mark.django_db
def test_api_ranking_updates_players_and_alliances(member):
    paste = submit(fixture_text(RANKING), member).paste
    assert paste.status == "ok"
    assert Player.objects.count() == 118
    player = Player.objects.get(name="Spieler001")
    assert (player.points, player.points_building, player.points_research, player.rank) == (4644, 2400, 2244, 1)
    assert player.alliance.tag == "ALD"
    assert PlayerScore.objects.filter(player=player).count() == 3
    assert Alliance.objects.get(tag="ALA").member_count == 45

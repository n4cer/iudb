"""Numbers behind the effect texts of buildings, as the planning uses them."""

import pytest

from techtree.effects import effects_of


@pytest.mark.parametrize(
    ("text", "key", "amount"),
    [
        ("+20 Eisen", "eisen", 20),
        ("+1.250,5 Eisen", "eisen", 1250.5),
        ("−20 Chemie/h", "chemie", -20),
        ("-20 Chemie/h", "chemie", -20),
        ("+19,65 Eis/h (effektiv)", "eis", 19.65),
        ("Betriebskosten: −1 Energie/h", "energie", -1),
    ],
)
def test_production_per_hour(text, key, amount):
    assert effects_of([text]).per_hour == {key: amount}


def test_several_values_in_one_text_and_in_several_add_up():
    effects = effects_of(["Betriebskosten: −1 Energie/h · −2 Credits/h", "+5 Energie/h", "+10 Forschungspunkte/h"])
    assert effects.per_hour == {"energie": 4, "credits": -2}
    assert effects.research == 10


def test_storage_and_housing():
    effects = effects_of(["+50.000 chemie_lagerkapazitaet", "+2.500 eis_wasser_lagerkapazitaet"])
    assert effects.storage == {"chemie": 50_000, "eis": 2500, "wasser": 2500}
    assert not effects.per_hour
    assert effects_of(["+100 Einwohnerkapazität"]).housing == 100


@pytest.mark.parametrize(
    "text",
    [
        "Bis zu 10 Credits/h (über Umwandlung einstellbar)",
        "+1.000 eis_wasser_bunkerkapazitaet",
        "+1.000 stahlbunkerkapazitaet",
        "Zufriedenheit: +0,1 pro Gebäude",
        "Bringt: Einmalig +500 Eisen",
        "+5 % Eisen",
        "+3 Scannerreichweite",
        "",
    ],
)
def test_what_is_no_fixed_production_is_left_out(text):
    assert not effects_of([text])


@pytest.mark.parametrize("text", ["Bis zu 20 Stahl/h (über Umwandlung einstellbar)", "stahl kapazitaet: 20"])
def test_a_conversion_is_no_fixed_production(text):
    # the building page names the consumption as well, which must not count twice
    effects = effects_of([text, "Verbrauch: −40 Eisen/h · −10 Energie/h (über Umwandlung einstellbar)"])
    assert effects.conversion == {"stahl": 20, "eisen": -40, "energie": -10}
    assert not effects.per_hour


@pytest.mark.parametrize(
    ("texts", "conversion"),
    [
        (["Bis zu 10 Wasser/h (über Umwandlung einstellbar)"], {"wasser": 10, "eis": -20, "energie": -5}),
        (
            ["wasserproduktionskapazitaet: 108", "Wasser-Energie pro Stunde: 54"],
            {"wasser": 108, "eis": -216, "energie": -54},
        ),
        (["vv4a kapazitaet: 20"], {"vv4a": 20, "stahl": -40}),
    ],
)
def test_water_and_vv4a(texts, conversion):
    effects = effects_of(texts)
    assert effects.conversion == conversion and effects.converts_to in ("wasser", "vv4a")


def test_a_rolling_mill_has_fixed_upkeep():
    assert effects_of(["vv4a kapazitaet: 20", "Betriebskosten: −20 Energie/h"]).per_hour == {"energie": -20}


def test_without_texts():
    assert not effects_of([]) and not effects_of(None)


def test_bonus_on_research_points():
    here, everywhere = effects_of(["forschung prozent: 8"]), effects_of(["forschung prozent global: 11"])
    assert (here.research_bonus, here.bonus_everywhere) == (0.08, False)
    assert (everywhere.research_bonus, everywhere.bonus_everywhere) == (0.11, True)
    assert here and not effects_of(["steuereinnahmen prozent: 50"])

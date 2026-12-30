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
        "Bis zu 20 Stahl/h (über Umwandlung einstellbar)",
        "Zufriedenheit: +0,1 pro Gebäude",
        "Bringt: Einmalig +500 Eisen",
        "+5 % Eisen",
        "+3 Scannerreichweite",
        "",
    ],
)
def test_what_is_no_fixed_production_is_left_out(text):
    assert not effects_of([text])


def test_without_texts():
    assert not effects_of([]) and not effects_of(None)

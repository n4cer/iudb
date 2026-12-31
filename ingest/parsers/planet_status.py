"""Planet status in the sidebar of almost every game page ("PLANETENSTATUS").

Layout (as of 2026-12-10)::

    AKTIVER PLANET
    [3:42:3] Homeworld
    PLANETENSTATUS
    ⛓️ Eisen(+330/h)
    7214
    👥 Bevölkerung(0/h)
    2250
    Frei: 100 / Gesamt: 2250 / Maximal: 2250
    😊 Zufriedenheit(+0,10/h)
    100,00 %
    🧊 Eis0,7% Eisabbau(−0,8/h)
    176
    🔬 Forschungspunkte
    487,31 FP/h
    LAGER
    ⛓️ Eisen ∞
    🧊💧 Eis/Wasser 5.000
    BUNKER
    ⛓️ Eisen 500

Since about 2026-12-11 the game shows a compact layout: name, rate and amount on lines of
their own, the population as "280 / 3250 / 3250" over "Frei / Gesamt / Maximal", and no
"AKTIVER PLANET" line any more::

    PLANETENSTATUS
    ⛓️ Eisen
    (+590/h)
    10674
    👥 Bevölkerung
    (0/h)
    280 / 3250 / 3250
    Frei / Gesamt / Maximal
    🧊 Eis
    98,68% Eisdichte
    (−2,1/h)
    2885

Other places that name the active planet (as of 2026-12-21):

- the desktop sidebar without the coordinates line: "AKTIVER PLANET", "2 eigene Planeten", "◈",
  "Heimatwelt" or "Kolonie", then the planet name;
- the start page in both layouts: "PLANETENÜBERSICHT", "Planet", "[3:42:3] Homeworld";
- the start page lists the own planets with work in progress under "AUSBAUSTATUS" as
  "3-42-3 · Homeworld" (only those, not all of them).

Without coordinates the record carries the name of the active planet or the planet name a page
shows ("Wirtschaftsübersicht von Homeworld"), plus the own planets of "AUSBAUSTATUS", and the
handler finds the planet among the member's known ones.

The block belongs to the active planet of the member who copied the page. ``ingest.services``
adds this record to every paste that contains the block; on its own (a page without a parser
of its own) the parser has a very low score.

On a phone it is easy to select only a part of the start page. The blocks "AUSBAUSTATUS" and
"FORSCHUNGSSTATUS" are read without "PLANETENSTATUS" as well.
"""

from __future__ import annotations

import re

from .base import ParsedRecord, Parser, ParseResult, register
from .build_queue import start_page_slots
from .tech_common import strip_symbols
from .util import clean_lines, parse_coords, parse_datetime, parse_float, parse_int, parse_percent

RATE_RE = re.compile(r"^(?P<head>.*?)\((?P<rate>[^()]*)/h\)$")
RATE_ONLY_RE = re.compile(r"^\((?P<rate>[^()]*)/h\)$")
LETTER_RE = re.compile(r"[A-Za-zÄÖÜäöüß]")
PAGE_PLANET_RE = re.compile(r"^Wirtschaftsübersicht von (?P<name>.+)$")
PLANET_KINDS = ("Heimatwelt", "Kolonie")
OWN_PLANET_RE = re.compile(r"^(\d+)-(\d+)-(\d+) · (.+)$")
BUILD_STATUS_END = frozenset({"SCHIFFSBAU", "FORSCHUNGSSTATUS", "PLANETENÜBERSICHT", "PLANETENSTATUS"})
# The name ends with a non-space character, so it cannot compete with "\s+" for spaces (no ReDoS).
STORE_RE = re.compile(
    r"^[^A-Za-zÄÖÜäöüß]*(?P<name>[A-Za-zÄÖÜäöüß](?:[\wÄÖÜäöüß/ .]*[\wÄÖÜäöüß/.])?)\s+(?P<value>∞|[\d.,]+)$"
)
# "Frei: 100 / Gesamt: 2250 / Maximal: 2250" or, compact, "280 / 3250 / 3250"
POPULATION_RE = re.compile(
    r"^(?:Frei:\s*)?([\d.]+)\s*/\s*(?:Gesamt:\s*)?([\d.]+)\s*/\s*(?:Maximal:\s*)?([\d.]+)$", re.IGNORECASE
)
NUMBER_CHARS = frozenset("0123456789.,")
# "13.931,5 / 35.000 FP" and "1.178,91 FP/h"
POINTS_RE = re.compile(r"^([\d.,]+) / ([\d.,]+) FP$")
POINTS_RATE_RE = re.compile(r"^([\d.,]+) FP/h$")


def _find_percent(text: str) -> tuple[int, str] | None:
    """The first "<number> %" in ``text`` as (start index, number), e.g. "Eis0,7% Eisabbau" -> (3, "0,7").

    A linear scan instead of a regex search, which backtracks polynomially on long digit runs.
    """
    pos = text.find("%")
    while pos != -1:
        end = pos
        while end > 0 and text[end - 1].isspace():
            end -= 1
        start = end
        while start > 0 and text[start - 1] in NUMBER_CHARS:
            start -= 1
        if start < end:
            return start, text[start:end]
        pos = text.find("%", pos + 1)
    return None


GERMAN_NUMBER_RE = re.compile(r"[+-]?\d[\d.]*,\d+")


def _number(text: str) -> float | None:
    """A rate or FP value of the sidebar. The page writes German numbers, so a comma is always
    the decimal sign: "+5,643/h" is 5.643, not 5643 as ``parse_float`` reads three digits."""
    text = text.replace("−", "-").replace("–", "-")
    match = GERMAN_NUMBER_RE.search(text)
    if match:
        return float(match.group().replace(".", "").replace(",", "."))
    return parse_float(text)


def _index(lines: list[str], label: str, start: int = 0) -> int | None:
    for index in range(start, len(lines)):
        if lines[index] == label:
            return index
    return None


def _coords_and_name(line: str) -> tuple[tuple[int, int, int], str] | None:
    """ "[3:42:3] Homeworld" -> ((3, 42, 3), "Homeworld")."""
    coords = parse_coords(line) if line.startswith("[") and "]" in line else None
    return (coords, line.split("]", 1)[1].strip()[:100]) if coords else None


def active_planet(lines: list[str]) -> tuple[tuple[int, int, int] | None, str]:
    """Coordinates (if shown) and name of the active planet, from the sidebar or the start page."""
    active = _index(lines, "AKTIVER PLANET")
    if active is not None and active + 1 < len(lines) and (found := _coords_and_name(lines[active + 1])):
        return found
    overview = _index(lines, "PLANETENÜBERSICHT")
    if overview is not None:
        for line in lines[overview + 1 : overview + 4]:
            if found := _coords_and_name(line):
                return found
    if active is not None:
        block = lines[active + 1 : active + 7]
        for index, line in enumerate(block[:-1]):
            if line in PLANET_KINDS:
                return None, block[index + 1][:100]
    return None, ""


def _own_planets(lines: list[str]) -> list[dict]:
    """The planets listed under "AUSBAUSTATUS" as "3-42-3 · Homeworld"."""
    start = _index(lines, "AUSBAUSTATUS")
    if start is None:
        return []
    planets = []
    for line in lines[start + 1 : start + 300]:
        if line in BUILD_STATUS_END:
            break
        if match := OWN_PLANET_RE.match(line):
            galaxy, system, position = (int(part) for part in match.groups()[:3])
            planets.append({"galaxy": galaxy, "system": system, "position": position, "name": match[4][:100]})
    return planets


def _store_resource(data: dict, head: str, rate: float | None, rest: list[str]) -> None:
    """Store one resource line: ``head`` like "Eis 98,68% Eisdichte", ``rest`` the amount line
    and the line after it."""
    head = re.sub(r"^[^A-Za-zÄÖÜäöüß]+", "", head)
    percent = _find_percent(head)
    name = (head[: percent[0]] if percent else head).strip()  # "Eis0,7% Eisabbau" -> "Eis"
    value = rest[0] if rest else ""
    if name == "Zufriedenheit":
        found = _find_percent(value)
        data["satisfaction"] = parse_percent(found[1]) if found else None
        data["satisfaction_per_hour"] = rate
        return
    entry = {"amount": parse_int(value), "per_hour": rate}
    if name == "Bevölkerung":
        population = next((m for line in rest if (m := POPULATION_RE.search(line))), None)
        if population:
            free, total, maximum = (parse_int(part) for part in population.groups())
            data["population"] = {"free": free, "total": total, "max": maximum}
            if POPULATION_RE.search(value):  # compact: the amount line is the population triple
                entry["amount"] = total
    if percent:
        entry["percent"] = parse_percent(percent[1])
    data["resources"][name] = entry


def parse_status(text: str) -> dict | None:
    """The planet status block as a dict, or None if the text has none."""
    lines = clean_lines(text)
    start = _index(lines, "PLANETENSTATUS")
    if start is None:
        return None
    data: dict = {"resources": {}, "storage": {}, "bunker": {}}
    coords, name = active_planet(lines)
    own = _own_planets(lines)
    if coords is None and name:
        # The start page names the active planet; "AUSBAUSTATUS" may give its coordinates.
        matches = [planet for planet in own if planet["name"].lower() == name.lower()]
        if len(matches) == 1:
            coords = (matches[0]["galaxy"], matches[0]["system"], matches[0]["position"])
    if coords:
        data["galaxy"], data["system"], data["position"] = coords
        data["planet_name"] = name
    elif name:
        data["active_planet_name"] = name
    else:
        page = next((m for line in lines if (m := PAGE_PLANET_RE.match(line))), None)
        if page:
            data["page_planet_name"] = page.group("name").strip()[:100]
    if own:
        data["own_planets"] = own

    storage_at = _index(lines, "LAGER", start)
    end = storage_at if storage_at is not None else min(len(lines), start + 60)
    index = start + 1
    while index < end:
        line = lines[index]
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if line.endswith("Forschungspunkte"):
            data["fp_per_hour"] = _number(following)
            index += 2
            continue
        match = RATE_RE.match(line)
        if match and LETTER_RE.search(match.group("head")):
            # "⛓️ Eisen(+330/h)" with the amount on the next line
            head, rate, rest, step = match.group("head"), match.group("rate"), lines[index + 1 : index + 3], 2
        else:
            # compact: "⛓️ Eisen", maybe "98,68% Eisdichte", then "(+590/h)" and the amount
            rate_at = index + 1
            if rate_at < end and not RATE_ONLY_RE.match(lines[rate_at]) and _find_percent(lines[rate_at]):
                rate_at += 1  # "98,68% Eisdichte"
            if rate_at >= end or not RATE_ONLY_RE.match(lines[rate_at]) or not LETTER_RE.search(line):
                index += 1
                continue
            head = " ".join(lines[index:rate_at])  # "Eis 98,68% Eisdichte"
            rate = RATE_ONLY_RE.match(lines[rate_at]).group("rate")
            rest, step = lines[rate_at + 1 : rate_at + 3], rate_at - index + 2
        _store_resource(data, head, _number(rate), rest)
        index += step

    if storage_at is not None:
        target = data["storage"]
        for line in lines[storage_at + 1 : storage_at + 30]:
            if line == "BUNKER":
                target = data["bunker"]
                continue
            match = STORE_RE.match(line)
            if not match:
                break
            value = match.group("value")
            target[match.group("name").strip()] = None if value == "∞" else parse_int(value)
    if not data["resources"]:
        return None
    return data


def status_record(text: str) -> ParsedRecord | None:
    data = parse_status(text)
    if data is None:
        return None
    warnings = []
    if not {"galaxy", "active_planet_name", "page_planet_name"} & data.keys():
        warnings.append("Aktiver Planet nicht auf der Seite; Zuordnung über die bekannten Planeten.")
    coords = f"{data['galaxy']}:{data['system']}:{data['position']}" if "galaxy" in data else "?"
    return ParsedRecord(kind="planet_status", label=f"Planetenstatus {coords}", data=data, warnings=warnings)


def _sidebar_research(lines: list[str]) -> dict | None:
    """The running research in the sidebar of almost every page, between the rate and "LAGER"::

        🔬 Forschungspunkte
        803,13 FP/h
        🧪 semiintelligente KI Technik
        4.862,6 / 70.000 FP

    Without a research "LAGER" follows at once: then the name is empty."""
    start = _index(lines, "PLANETENSTATUS")
    end = None if start is None else _index(lines, "LAGER", start)
    if end is None:
        return None
    block = lines[start:end]
    at = next((i for i, line in enumerate(block) if line.endswith("Forschungspunkte")), None)
    rate = POINTS_RATE_RE.match(block[at + 1]) if at is not None and at + 1 < len(block) else None
    if rate is None:
        return None
    if len(block) == at + 2:
        return {"name": ""}
    points = POINTS_RE.match(block[at + 3]) if len(block) > at + 3 else None
    name = strip_symbols(block[at + 2])[:150]
    if points is None or not name:
        return None
    return {
        "name": name,
        "points": _number(points[1]),
        "points_needed": _number(points[2]),
        "fp_per_hour": _number(rate[1]),
    }


def _start_page_research(lines: list[str]) -> dict | None:
    """The running research of the block "FORSCHUNGSSTATUS", which names the time it is done as well."""
    start = _index(lines, "FORSCHUNGSSTATUS")
    if start is None or lines[start + 1 : start + 2] != ["Aktuelle Forschung"] or len(lines) < start + 3:
        return None
    data = {"name": lines[start + 2][:150]}
    for line in lines[start + 3 : start + 12]:
        if line in BUILD_STATUS_END:
            break
        if match := POINTS_RE.match(line):
            data["points"], data["points_needed"] = _number(match[1]), _number(match[2])
        elif match := POINTS_RATE_RE.match(line):
            data["fp_per_hour"] = _number(match[1])
        elif line.startswith("Voraussichtliche Fertigstellung"):
            data["completes_at"] = parse_datetime(line)
    return data


def research_record(text: str) -> ParsedRecord | None:
    """What the member is researching, None if the page does not tell."""
    lines = clean_lines(text)
    data = _start_page_research(lines) or _sidebar_research(lines)
    if data is None:
        return None
    label = f"Laufende Forschung {data['name']}" if data["name"] else "Keine laufende Forschung"
    return ParsedRecord(kind="research_status", label=label, data={**data, "from_page": True})


def queue_record(text: str) -> ParsedRecord | None:
    """The build queues of the start page ("AUSBAUSTATUS"). ``complete``: planets it does not list
    have nothing to build. If the text ends within the block, the last planet may be cut off and is
    left out: its missing orders would look like free slots."""
    lines = clean_lines(text)
    start = _index(lines, "AUSBAUSTATUS")
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i] in BUILD_STATUS_END), None)
    blocks: list[tuple[re.Match, list[str]]] = []
    for line in lines[start + 1 : end]:
        if match := OWN_PLANET_RE.match(line):
            blocks.append((match, []))
        elif blocks:
            blocks[-1][1].append(line)
    warnings = []
    if end is None and blocks:
        cut = blocks.pop()[0]
        warnings.append(
            f"Der Text endet mitten in „AUSBAUSTATUS“. {cut[4][:100]} fehlt vielleicht etwas und wurde ausgelassen: "
            "bitte die ganze Seite kopieren."
        )
    planets = []
    for match, block in blocks:
        slots, orders = start_page_slots(block)
        if slots:
            coords = [int(part) for part in match.groups()[:3]]
            planets.append({"coords": coords, "name": match[4][:100], "slots": slots, "orders": orders})
    if not planets:
        return None
    count = sum(len(planet["orders"]) for planet in planets)
    return ParsedRecord(
        kind="build_queue",
        label=f"Bauschleifen von {len(planets)} Planeten ({count} Gebäude)",
        data={"planets": planets, "complete": end is not None},
        warnings=warnings,
    )


def sidebar_records(text: str) -> list[ParsedRecord]:
    """What almost every page tells next to its own content, and the blocks of the start page."""
    return [record for record in (research_record(text), queue_record(text), status_record(text)) if record]


@register
class PlanetStatusParser(Parser):
    key = "planet_status"
    label = "Planetenstatus"
    # 6: running research and the build queues of the start page
    # 7: these blocks also without "PLANETENSTATUS"; a planet that is cut off is left out
    version = 7

    def recognize(self, text: str) -> float:
        # Only for pages without a parser of their own; every other parser scores higher.
        if not any(block in text for block in ("PLANETENSTATUS", "AUSBAUSTATUS", "FORSCHUNGSSTATUS")):
            return 0.0
        return 0.05 if sidebar_records(text) else 0.0

    def parse(self, text: str) -> ParseResult:
        return ParseResult(records=sidebar_records(text))

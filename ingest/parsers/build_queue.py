"""The build queue as copied pages show it.

Start page, block "AUSBAUSTATUS", every own planet with something to build::

    3-42-3 · Homeworld
    Bauplatz 1
    Bevölkerungszentrum
    Im Bau
    Fertig um 21.12., 10:10 Uhr
    12:37:18
    Abbruch
    ×
    Bauplatz 2
    –
    Frei

Depending on the browser an entry comes on one line ("Bauplatz 1kleines StahlwerkIm BauFertig um
21.12., 15:20 Uhr02:48:32"). Planets without work are not listed (all 119 planet blocks copied until
2026-12-30 had some).

Buildings page, only the active planet::

    BAUPLATZ 01
    Im Bau
    🏗️
    SpacePort
    06:04:39 verbleibend
    Abbruch
    ×
    Fertig um 16:51 Uhr

with "(20.12.2026)" behind the time if it is another day, and "Freier Bauplatz" for a free slot.

An order is ``{"name", "waiting", "remaining_seconds", "clock": [h, m], "date": [d, m, year]}``. The
pages do not name the current time, so the handler works out the end from the time of the paste.
"""

from __future__ import annotations

import re

from .tech_common import strip_symbols
from .util import REMAINING_RE, remaining_seconds

SLOT_RE = re.compile(r"^BAUPLATZ (\d+)", re.IGNORECASE)
ENDS_RE = re.compile(
    r"Fertig um (?:(?P<d>\d{1,2})\.(?P<mo>\d{1,2})\.(?P<y>\d{4})?, )?(?P<h>\d{1,2}):(?P<m>\d{2}) Uhr"
    r"(?: \((?P<d2>\d{1,2})\.(?P<mo2>\d{1,2})\.(?P<y2>\d{4})\))?"
)
# The state stands behind the name, on the start page maybe without a line break.
STATE_RE = re.compile(r"(Im Bau|Warteschlange)\s*(?=Fertig um|$)", re.MULTILINE)


def _slots(lines: list[str]) -> list[list[str]]:
    """The lines of each slot, without "Bauplatz 1" itself."""
    slots: list[list[str]] = []
    for line in lines:
        if match := SLOT_RE.match(line):
            slots.append([line[match.end() :]])
        elif slots:
            slots[-1].append(line)
    return slots


def _order(name: str, state: str, rest: str) -> dict:
    ends, order = ENDS_RE.search(rest), {"name": strip_symbols(name)[:150], "waiting": state == "Warteschlange"}
    left = REMAINING_RE.search(ENDS_RE.sub(" ", rest))
    order["remaining_seconds"] = remaining_seconds(left[0]) if left else None
    order["clock"], order["date"] = None, None
    if ends:
        order["clock"] = [int(ends["h"]), int(ends["m"])]
        day, month, year = ends["d"] or ends["d2"], ends["mo"] or ends["mo2"], ends["y"] or ends["y2"]
        if day:
            order["date"] = [int(day), int(month), int(year) if year else None]
    return order


def start_page_slots(lines: list[str]) -> tuple[int, list[dict]]:
    """(number of slots, orders) of one planet under "AUSBAUSTATUS"."""
    slots, orders = _slots(lines), []
    for slot in slots:
        text = "\n".join(slot)
        if (state := STATE_RE.search(text)) and strip_symbols(text[: state.start()]):
            orders.append(_order(text[: state.start()], state[1], text[state.end() :]))
    return len(slots), orders


def buildings_page_slots(lines: list[str]) -> tuple[int, list[dict]]:
    """(number of slots, orders) at the top of the buildings page."""
    slots, orders = _slots(lines), []
    for slot in slots:
        words = [line for line in slot[:8] if strip_symbols(line)]
        if len(words) >= 2 and words[0] in ("Im Bau", "Warteschlange"):
            orders.append(_order(words[1], words[0], "\n".join(words[2:])))
    return len(slots), orders

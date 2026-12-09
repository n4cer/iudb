"""Alliance member list (page "Allianzen" → "Übersicht").

Layout (as of 2026-12-09)::

    MEINE ALLIANZ
    [TAG] Testallianz
    Noch keine Beschreibung vorhanden.

    Mitglieder (14)
    SpielerA
    HP
    SpielerB
    HC
    SpielerC
    Mitglied
    …

Each member is a name line followed by a rank line. The count in "Mitglieder (n)" bounds the
list, so the game navigation copied around it is ignored. Unknown ranks are kept verbatim
with a warning.
"""

from __future__ import annotations

import re

from .base import ParsedRecord, Parser, ParseResult, register
from .util import clean_lines

HEADING_RE = re.compile(r"^MEINE ALLIANZ$", re.IGNORECASE)
ALLIANCE_RE = re.compile(r"^\[(?P<tag>[^\]]{1,20})\]\s*(?P<name>.+)$")
MEMBERS_RE = re.compile(r"^Mitglieder\s*\((?P<count>\d+)\)$", re.IGNORECASE)
RANKS = {"hp": "hp", "hc": "hc", "mitglied": "member"}


@register
class AllianceMembersParser(Parser):
    key = "alliance_members"
    label = "Allianz-Mitgliederliste"
    version = 1

    def recognize(self, text: str) -> float:
        if re.search(r"^\s*MEINE ALLIANZ\s*$", text, re.MULTILINE | re.IGNORECASE) and re.search(
            r"^\s*Mitglieder\s*\(\d+\)\s*$", text, re.MULTILINE | re.IGNORECASE
        ):
            return 0.9
        return 0.0

    def parse(self, text: str) -> ParseResult:
        lines = clean_lines(text)
        result = ParseResult()
        tag = name = ""
        start = count = None
        for index, line in enumerate(lines):
            if HEADING_RE.match(line) and index + 1 < len(lines):
                match = ALLIANCE_RE.match(lines[index + 1])
                if match:
                    tag, name = match.group("tag").strip(), match.group("name").strip()
            match = MEMBERS_RE.match(line)
            if match:
                start, count = index + 1, int(match.group("count"))
                break
        if start is None:
            return result

        members = []
        warnings = []
        index = start
        while index < len(lines) and len(members) < count:
            player = lines[index]
            rank_text = lines[index + 1] if index + 1 < len(lines) else ""
            rank = RANKS.get(rank_text.lower())
            if rank is None and rank_text and len(rank_text) <= 20 and " " not in rank_text:
                # unknown rank label (e.g. renamed by the game): keep it, but do not map it
                warnings.append(f"Unbekannter Rang „{rank_text}“ bei {player}.")
            members.append({"name": player, "rank": rank or "", "rank_label": rank_text})
            index += 2

        if len(members) != count:
            warnings.append(f"{len(members)} von {count} Mitgliedern gefunden; die Kopie ist wohl unvollständig.")
        if members:
            result.records.append(
                ParsedRecord(
                    kind="alliance_members",
                    label=f"Mitgliederliste {('[' + tag + '] ') if tag else ''}{name}".strip(),
                    data={"tag": tag, "name": name, "members": members, "complete": len(members) == count},
                    warnings=warnings,
                )
            )
        return result

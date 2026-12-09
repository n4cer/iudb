"""Diplomacy page ("Allianzen" → "Diplomatie").

Layout (as of 2026-12-09)::

    AUSSENPOLITIK
    0
    Kriege
    2
    Nichtangriffspakte
    Bestehende Beziehungen
    [ALC] Allianz C
    Seit 18.11.2026, 05:49
    Nichtangriffspakt
    Offene Verhandlungen

Each relation is an alliance line, a "Seit …" line and the kind of relation. The counters at
the top tell whether the list is complete.
"""

from __future__ import annotations

import re

from .base import ParsedRecord, Parser, ParseResult, register
from .util import clean_lines, parse_datetime

ALLIANCE_RE = re.compile(r"^\[(?P<tag>[^\]]{1,20})\]\s*(?P<name>.*)$")
END_MARKERS = {"offene verhandlungen", "diplomatische aktion"}
COUNTERS = {"kriege": "war", "nichtangriffspakte": "nap", "bündnisse": "ally"}


def relation_status(label: str) -> str:
    lowered = label.lower()
    if "nichtangriff" in lowered or lowered == "nap":
        return "nap"
    if "krieg" in lowered:
        return "war"
    if "bündnis" in lowered or "buendnis" in lowered:
        return "ally"
    return ""


@register
class DiplomacyParser(Parser):
    key = "diplomacy"
    label = "Diplomatie"
    version = 1

    def recognize(self, text: str) -> float:
        if re.search(r"^\s*Bestehende Beziehungen\s*$", text, re.MULTILINE) and "Nichtangriffspakt" in text:
            return 0.9
        return 0.0

    def parse(self, text: str) -> ParseResult:
        lines = clean_lines(text)
        result = ParseResult()
        try:
            start = next(i for i, line in enumerate(lines) if line.lower() == "bestehende beziehungen")
        except StopIteration:
            return result

        expected: dict[str, int] = {}
        for index, line in enumerate(lines[:start]):
            status = COUNTERS.get(line.lower())
            if status and index and lines[index - 1].isdigit():
                expected[status] = int(lines[index - 1])

        relations: list[dict] = []
        warnings: list[str] = []
        current = None
        for line in lines[start + 1 :]:
            if line.lower() in END_MARKERS:
                break
            match = ALLIANCE_RE.match(line)
            if match:
                current = {"tag": match.group("tag"), "name": match.group("name").strip(), "since": None, "label": ""}
                relations.append(current)
                continue
            if current is None:
                continue
            if line.lower().startswith("seit"):
                since = parse_datetime(line)
                current["since"] = since.isoformat() if since else None
            elif not current["label"]:
                current["label"] = line

        for relation in relations:
            relation["status"] = relation_status(relation["label"])
            if not relation["status"]:
                warnings.append(f"Unbekannte Beziehung „{relation['label']}“ zu [{relation['tag']}].")
        found = {status: sum(1 for r in relations if r["status"] == status) for status in expected}
        complete = bool(expected) and found == expected
        if expected and not complete:
            warnings.append("Die Zahl der Beziehungen passt nicht zu den Zählern; die Kopie ist wohl unvollständig.")
        result.records.append(
            ParsedRecord(
                kind="diplomacy",
                label=f"Diplomatie ({len(relations)} Beziehungen)",
                data={"relations": relations, "complete": complete},
                warnings=warnings,
            )
        )
        return result

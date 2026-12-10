# Parsers

A parser recognizes a specific game page in pasted text and turns it into records.

## What happens on paste

1. The text is stored as a `Paste` (raw, with a hash). An identical text is not stored twice.
2. Every parser scores the text with `recognize()` (0 to 1). The highest score wins.
3. `parse()` returns `ParsedRecord` objects with a `kind`, e.g. `geo_scan` or `tech_item`.
4. For each `kind`, a **handler** in the responsible app stores the record
   (`scans/handlers.py`, `techtree/handlers.py`). Result: created, updated, unchanged or
   duplicate.
5. If nothing matches, the text is kept with status "unrecognized".

## Existing parsers

| Key | File | Recognizes | Status |
|---|---|---|---|
| `geo_report` | `ingest/parsers/geo_report.py` | message "Geologischer Sondierungsbericht: 3-42-3" (opened) | format since 2026-12-07, verified with a real report from 2026-12-09; the older format is deliberately dropped |
| `research_info` | `ingest/parsers/research_info.py` | Forschung → click on a technology (dialog with "· EVO n"), including prototypes | verified with real copies from 2026-12-09; status lines ("Forschung abgeschlossen") and "Keine Angaben hinterlegt." are not read as names (v2) |
| `research_overview` | `ingest/parsers/research_overview.py` | research overview (cards "category / EVO n / name / status") | verified with a real copy from 2026-12-09 |
| `building_info` | `ingest/parsers/building_info.py` | buildings page: full list and/or expanded entries | verified with real copies from 2026-12-09 |
| `alliance_members` | `ingest/parsers/alliance_members.py` | Allianzen → Übersicht ("MEINE ALLIANZ", "Mitglieder (n)" with name/rank pairs) | verified with a real copy from 2026-12-09 |
| `galaxy_map` | `ingest/parsers/galaxy.py` | Galaxie → one galaxy ("Galaxiekarte", "Galaxie n", lines "g-s" with status) | verified with a real copy from 2026-12-09 |
| `galaxy_system` | `ingest/parsers/galaxy.py` | Galaxie → one solar system ("Sonnensystem g-s", planet table or "✦ Sternentor") | verified with real copies from 2026-12-09 |
| `highscore` | `ingest/parsers/highscore.py` | Rangliste, players or alliances (tab-separated table starting with "Rang") | verified with real copies from 2026-12-09 |
| `diplomacy` | `ingest/parsers/diplomacy.py` | Allianzen → Diplomatie ("Bestehende Beziehungen") | verified with a real copy from 2026-12-09 |

What to copy (in-game menu names are German):

- **Geo scan:** Nachrichten → Flottenberichte → open the report → Ctrl+A, Ctrl+C. The page
  navigation may be included.
- **Research:** Forschung → click a technology so the detail dialog is open → copy.
- **Research overview:** Forschung → enable "Abgeschlossene Forschungen anzeigen" → copy.
  Creates missing technologies with their category and marks completed ones as owned for you.
- **Buildings:** Gebäude → copy the whole page (preferably with "Ausgeblendete anzeigen"). This
  yields category, costs, build time, workers, build limit and effects, and marks what you
  already own. **Requirements and base costs** only appear in the expanded entry: click the
  building and copy again. A later list copy does not delete that information.

Notes on building costs from the list: they apply to the next unit or the next level. For level
buildings from level 1 on they are ignored. For buildings you already own they count as
"observed" (some, e.g. labs, get more expensive with every unit) and never overwrite costs that
are already known.

- **Alliance members:** Allianzen → Übersicht → copy. Applies the in-game ranks (HP/HC/Mitglied)
  to matching iudb accounts. Only pastes by an admin, HP or HC are applied; HP/HC can only set
  ranks below their own (an HC cannot appoint HCs). The result lists players without an iudb
  account. An older paste never overrides a newer rank (later paste or manual change).

- **Galaxy map:** Galaxie → choose a galaxy → copy. Records every system of the galaxy, marks
  discovered systems, stargates and features such as nebulae. "Unbekannt" only means the
  submitter has not discovered the system yet; it never undoes a discovery by someone else.
- **Solar system:** Galaxie → open a system → copy. Stores planet type, object type, owner,
  alliance tag, planet name and points per position. Owners become players, tags become
  alliances. A changed owner is recorded as "besiedelt", "Besitzer gewechselt" or "verlassen",
  and active reservations of a planet that is now colonised end automatically.
- **Ranking:** Rangliste → Spieler or Allianzen → copy. Player ranking: rank, points, alliance
  and HP/HC per player, plus a points history. The category (Gesamt, Gebäude, Forschung) comes
  from the points column; only the total ranking sets rank and alliance. The game marks the
  own row with a "Du" badge that is copied glued to the name ("SpielerMDu"); the parser removes
  it if exactly one name ends in "Du" (since parser version 2). Alliance ranking: name, members
  and points (total only).
- **Diplomacy:** Allianzen → Diplomatie → copy. Sets NAP and war per alliance. Only pastes by an
  admin, HP or HC are applied. When the counters show the list is complete, NAPs and wars that
  are no longer listed are reset to neutral; a manually set Bündnis stays.

The game shows no date on these pages, so the time of pasting counts as the time of
observation. A paste never overrides data seen later (e.g. on `reparse`).

Geo reports: special properties (e.g. "Gold", "Natürliche Quelle: 15 / h") are combined into
"Natürliche Quelle (15 / h), Gold"; the scan list can filter on them.

Not yet supported: transport reports and other messages (stored as "unrecognized" so they can be
parsed later).

Research requirements name buildings only by their internal name (e.g. `universitaet`). They are
mapped to the building "Universität" via the slug as soon as its page is pasted.

## When the game changes a format

1. Put a real copy of the new page into `tests/fixtures/` as a fixture (anonymized, see the
   README there).
2. Write a test that checks the expected values and adapt the parser until it passes. Keep old
   fixtures so old reports keep working.
3. Bump `version` in the parser.
4. After deploying the update: `python manage.py reparse --outdated`.

New, unknown fields in a geo scan automatically go into `extra` and are shown on the planet page.
That way a format change is noticed without losing data.

## Adding a new parser

```python
# ingest/parsers/my_parser.py
from .base import ParsedRecord, Parser, ParseResult, register


@register
class MyParser(Parser):
    key = "my_parser"
    label = "Meine Seite"  # shown to users, so German
    version = 1

    def recognize(self, text):
        return 0.9 if "Eindeutige Überschrift" in text else 0.0

    def parse(self, text):
        return ParseResult(records=[ParsedRecord(kind="my_kind", label="…", data={...})])
```

Then add the module to `MODULES` in `ingest/parsers/__init__.py` and register a handler with
`@handles("my_kind")` in the domain app (example: `scans/handlers.py`). The handler returns an
`Outcome` and must be idempotent, because `reparse` calls it again.

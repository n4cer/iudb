# Plan

Ideas, user feedback and open topics for iudb. One section per topic. When a topic is done,
note the commit or PR and move it to "Done"; drop it if it is rejected (with a short reason).

Status values: `idea` (not yet evaluated), `open` (agreed, not started), `in progress`,
`blocked`, `done`, `rejected`.

## Open

### Review the geo scan rating

- **Status:** in progress (first version implemented; weights still need checking in the game)
- **Source:** maintainer, 2026-12-09
- **Area:** `scans` (`scans/rating.py`, `scans/filters.py`, `SiteSettings`)

Goal: check whether the rating fits the game. Decide which values should lead to which rating,
then write the rules down (in `docs/` and as help text on the scan pages).

Done (2026-12-09), described in [docs/rating.md](docs/rating.md):

- New score ("Punkte") modelled on the iwdb (see below): densities + life conditions / 4 + moon +
  special properties. Moon and special points are site settings. Sortable, filterable
  ("Punkte ab"), in the CSV export, with a breakdown on the planet page and in the tooltip.
- The tier ("sehr gut" / "mittel" / "schwach") is derived from the score with point thresholds
  (defaults 250 / 150, site settings) instead of life conditions; at first it was based on life
  conditions only, which contradicted the score (e.g. 292 points but "schwach").
  "Eisquelle" stays a separate mark for ice planets without life conditions.
- The tier filter follows `rate()`; new filter "schwach".
- Explanation box "So wird bewertet" on the scan list.
- `manage.py rating_stats` shows the score distribution to choose the thresholds.

Still open:

- Are the weights right for IceUniverse (iron and chemicals full, ice density half, life
  conditions a quarter)? They come from Icewars.
- Point values for special properties are guesses: Gold +30 and Natürliche Quelle +5 are taken
  from the iwdb (Gold, mystische Quelle), Wenig Rohstoffe −25 is our own guess. Which specials
  exist in the game, and what do they do?
- Gravity and the natural ice amount (`ice_amount`) do not count yet. Does high gravity cost
  something (e.g. higher costs), and should ice planets be rated by `ice_amount`?
- Are 250 / 150 points the right tier thresholds? Check with `rating_stats` once there are
  enough real scans (the test data ranges from 167 to 292).
- Does one score fit all uses, or are separate ratings needed (settlement vs. resources)?

Reference: rating of the old iwdb (`rating()` in `includes/function.php`, identical in the
local archive r281 and in GitHub Olias/iwdb):

```
Rohstoffe = Eisengehalt + Chemievorkommen + Eisdichte / 2 + Lebensbedingungen / 4
Teiler    = Gebäudekosten × Gebäudedauer × Schiffskosten × Schiffsdauer   (0 → 1)
Rating    = Rohstoffe / Teiler + Besonderheiten
```

Specials: Asteroidengürtel +40, Gold +30, roter Nebel +30, Mond +25, gelber/grüner/violetter
Nebel +15, blauer Nebel +10, Ureinwohner +5, mystische Quelle +5, instabiler Kern −50,
planetarer Ring −50. The number was coloured by life conditions only: red < 75 %, yellow
75–95 %, green ≥ 95 %. IceUniverse reports have no cost or duration modifiers, so iudb has no
divisor.

### Import JSON from the game API

- **Status:** in progress (research, buildings, ranking, galaxy list, systems, solar system with
  geo scans and file upload done, 2026-12-10)
- **Source:** user, 2026-12-10, based on observations of the game front end
- **Area:** `ingest/parsers/api_json.py`, `techtree` (`TechItem.game_id`)

Members paste or upload JSON responses of `api.iceuniverse.de` (`/research`,
`/buildings?planetId=…`, `/ranking/overview`, galaxy list, systems of a galaxy, solar system)
copied from the browser's developer tools. iudb never calls the API and
accepts no cookies. See `docs/parser.md`.

Open:

- **Permission:** whether using the API is allowed is not confirmed. Ask the operator. If it is
  not allowed, remove the parsers (stored pastes stay and are shown as unrecognized after
  `reparse`).
- The level of detail may change at any time (alpha); the parsers are tolerant, but expect to
  bump their versions.
- Not yet: `/planet`, `/planets`, `/shipyard`.
- Solar system JSON: the text label for colonies other than the home world is assumed to be
  "Kolonie"; check against a system view with a colony.
- A per-entry diff against the previous import is covered by `TechItemRevision`; a summary view
  "what changed in the last import" could help with alpha balancing.
- Text pastes of a name that exists as research and building ("Biosphären") now go to the item
  of the matching kind, but an older database may already have mixed them into one item.

## Done

### Derive "owned" buildings from owned research

- **Status:** done (2026-12-10)
- **Source:** user feedback, 2026-12-09
- **Area:** `techtree` (owned marks, path planner)

Original message (German, verbatim):

> verbesserungsvorschlag: wenn forschungen markiert sind als "vorhanden" dann die gebäude, die
> sich daraus bauen lassen, ebenfalls gleich als "vorhanden" markieren sofern alle
> voraussetzungen erfüllt sind dafür

Summary: when a member marks research as owned ("vorhanden"), buildings whose requirements are
then all met should be marked as owned too.

Notes and questions:

- "Owned" for a building currently means it is built, while all requirements met only means it
  *can* be built. Decide whether the derived state is the same `OwnedTech` mark or a separate
  state such as "baubar" (buildable), shown in the list, detail page and planner.
- Requirements may have `min_level`; owned marks have no level. Decide how levelled
  requirements count (ignore the level, or treat them as not met).
- Requirements come per origin page (`Requirement.origin`); use the union of all statements.
  Placeholder items (`is_placeholder`) have unknown requirements and must not be derived.
- Should derivation cascade (building → items that need the building), or only one step from
  research to buildings?
- Triggers: manual toggle (`toggle_owned`) and pastes (`_sync_owned` in
  `techtree/handlers.py`). If marks are stored, removing a research mark must also handle the
  derived marks, and `reparse` must stay idempotent. A computed state (no stored marks) avoids
  both problems.

Decision and implementation (2026-12-10): a computed state "baubar" instead of stored marks
(`buildable_ids` in `techtree/graph.py`). An item is buildable when it is a building, ship or
defense, not owned, not a placeholder, has at least one known requirement and all of them are
owned (union over all origins). `min_level` is ignored, and it does not cascade. Shown in the
list (card mark and status filter "baubar"), on the detail page (badge, "Ermöglicht" chips) and
on the map (node style, tooltip, info panel, legend). Nothing is stored, so toggling marks and
`reparse` need no follow-up.

### Docker test commands in AGENTS.md do not work

- **Status:** done (2026-12-09)
- **Source:** found while testing the rating, 2026-12-09

The documented `docker compose -f compose.yaml -f compose.<db>.yaml run --rm web pytest` failed:
the image had no pytest, the MariaDB user could not create `test_iudb`, and a `.env` was needed.

Fix: `compose.test.yaml` with services `test-sqlite`, `test-postgres` and `test-mariadb`
(own project name `iudb-test`, databases on tmpfs, no `.env`, MariaDB tests as root like CI)
and a `test` stage in the Dockerfile with the dev extras. The runtime image is unchanged and
still the default target. Also added `tests/fixtures/eingang` to `.dockerignore`: raw game
copies were copied into images built from a working copy that had them.

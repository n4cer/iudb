# Plan

Ideas, user feedback and open topics for iudb. One section per topic. When a topic is done,
note the commit or PR and move it to "Done"; drop it if it is rejected (with a short reason).

Status values: `idea` (not yet evaluated), `open` (agreed, not started), `in progress`,
`blocked`, `done`, `rejected`.

## Open

### Derive "owned" buildings from owned research

- **Status:** idea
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

### Review the geo scan rating

- **Status:** idea
- **Source:** maintainer, 2026-12-09
- **Area:** `scans` (`scans/rating.py`, `scans/filters.py`, `SiteSettings`)

Goal: check whether the rating fits the game. Decide which values should lead to which rating,
then write the rules down (in `docs/` and as help text on the scan pages).

How it works today (`rate()` in `scans/rating.py`):

| Rating | Rule |
|---|---|
| Eisquelle | no life conditions (empty or 0) and the planet type starts with "Eis" |
| sehr gut | life conditions ≥ `rating_very_good_min` (default 140 %) |
| mittel | life conditions ≥ `rating_medium_min` (default 60 %) |
| schwach | below that |
| – | no scan, or no life conditions on a planet that is not an ice planet |

Questions:

- Only life conditions count. The scan also records ice amount, iron, chemicals and ice
  density, gravity, moon and specials (`Besonderheiten`), and none of these affect the rating.
  Which of them matter for colonizing, and how much?
- Are 140 % and 60 % the right thresholds? Are life conditions above 100 % common?
- Does one rating fit all uses (a colony to settle, a source of ice or resources), or are
  separate ratings needed, e.g. a settlement rating and a resource rating?
- Can ice planets be rated in more detail than "Eisquelle", e.g. by `ice_amount` and
  `ice_density`?
- The filter differs from `rate()`: "Eisquelle" filters on `Planet.planet_type` starting with
  "eis" and ignores life conditions, while `rate()` uses the scan's planet type and requires
  life conditions to be empty or 0. There is no filter for "schwach". Make the filter and
  `rate()` follow one rule.

## Done

_Nothing yet._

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

## Done

_Nothing yet._

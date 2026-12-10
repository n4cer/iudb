# Sample texts for the parser tests

Fixture contents are copied from the game and therefore German. Files with `synthetic_` in their
name are **hand-made**, not copied from the game. They mimic the format as far as it is known and
are replaced by real copies once those are available.

To add a real copy:

1. Open the page or report in the game, press Ctrl+A, Ctrl+C.
2. Paste it into `eingang/` (gitignored) as a new UTF-8 `.txt` file.
3. **Anonymize** it: replace other players' and alliances' names with `SpielerA`, `AllyB`, etc.,
   and replace your own coordinates. Then move it here with a descriptive name, e.g.
   `geo_report_2026-12-10.txt`.
4. Add the expected values to the matching test.

JSON responses of the game API (`api_*.json`) are stored compact as received. Anonymize
`username` and alliance `name`/`tag` in rankings and `firstResearcher.username` in research the
same way (`Spieler001` by total rank, `ALA`/`Allianz A` by alliance rank). The buildings response
contains no player names or coordinates. In galaxy and system responses, replace the own
coordinates like the text pages do (galaxy 2 → 3, system 99 ↔ 42) and the owner's name, alliance
tag and ids (`SpielerM`, `TAG`).

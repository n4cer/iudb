# Geo scan rating

Every geo scan gets two values, shown side by side in the scan list, on the planet page and in
the CSV export. The rules are also explained on the scan list ("So wird bewertet").

## Tier (Bewertung)

Based on the life conditions only:

| Tier | Rule |
|---|---|
| sehr gut | life conditions ≥ "Bewertung „sehr gut“ ab" (default 140 %) |
| mittel | life conditions ≥ "Bewertung „mittel“ ab" (default 60 %) |
| schwach | below that |
| Eisquelle | planet type starts with "Eis" and the life conditions are empty or 0 |
| – | no scan, or no life conditions on a planet that is not an ice planet |

The "Bewertung" filter uses the same rules ("mittel+" includes "sehr gut").

## Score (Punkte)

A number for comparing planets, modelled on the rating of the old iwdb:

```
Punkte = Eisendichte + Chemiedichte + Eisdichte / 2 + Lebensbedingungen / 4
       + points for a moon
       + points for each configured special property found in "Besonderheiten"
```

- Missing values count as 0. A scan without any density or life conditions has no score.
- Moon and special points are set under **Einstellungen**. Defaults: moon 25, `Gold = 30`,
  `Natürliche Quelle = 5`, `Wenig Rohstoffe = -25`. One special per line as `Name = Punkte`;
  the name is searched in the special properties text, ignoring case for ASCII letters (on
  SQLite, umlauts must match in case, so write the name as the game does).
- The weights of the densities and life conditions are fixed in `scans/rating.py` (`WEIGHTS`).
- The iwdb divided the sum by cost and duration modifiers of the planet. IceUniverse reports
  have no such values, so there is no divisor.
- The scan list can be sorted by score and filtered with "Punkte ab". The tooltip of a score
  and the planet page show how it is made up.

The score is computed twice: in Python for display (`score_parts`) and as a database
expression for sorting and filtering (`score_expression`). Both must stay in step; a test
checks that they agree.

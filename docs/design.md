# Design

iudb uses [Pico CSS](https://picocss.com) (vendored, dark theme) with its own layer in
`core/static/iudb/css/app.css`; pages under `/ausbauplan/` add `planning.css`. There is no build
step: plain CSS with custom properties. This page lists the menu, colours and components, so new
pages look like the existing ones.

## Menu

`core/navigation.py` is the only place that knows the menu: areas (`AREAS`) with their pages
(`Page`: URL name, label, one line on what the page is good for, the right it needs, further words
to find it by). Everything else reads it:

- the top bar: one entry per area, its pages open on hover and with the keyboard,
- the tabs under the top bar: the pages of the current area,
- on phones a bar at the bottom (Start, Suchen, Einfügen, Planung, Menü) and a menu with all pages,
- the search (`Strg+K`, `/` or the magnifier), which also finds coordinates, players, alliances,
  planets, tech items, plans and team goals (`core/search.py`).

A new page is added to its area there, and nowhere else. A detail page needs no entry: it belongs to
the page with the longest address in front of it, so `/flotte/abwehr/3/` marks "Abwehr". `right` is a
property of the user that also guards the view; `tests/test_navigation.py` compares the two for
every page. `open_counts` puts a number behind a page, `ALARMS` makes it a warning.

So a page head has no links to neighbouring pages. It holds the title and, in its `<nav>`, the way
back from a form and actions such as "Neue Bestellung". Modes of one page (a period, open or closed)
are a `nav.subnav`.

## Colours

The theme ("ice crystals in deep space") overrides Pico's variables at the top of `app.css`:
a dark blue background with a faint star field, ice blue as primary colour, cards with a thin
light border (`--line`).

| Variable | Use |
|---|---|
| `--pico-primary`, `--pico-primary-background` | links, active pills, primary buttons (dark text on ice blue) |
| `--line`, `--line-strong` | hairline around cards, panels and tiles; around small buttons |
| `--text`, `--text-strong` | text; big numbers and highlighted values. Inside links and buttons use `--text`, Pico gives `--pico-color` another value there |
| `--warn` | warnings, "soon", late |
| `--res-iron`, `--res-chem`, `--res-ice`, `--res-life` | iron, chemicals, ice and life conditions in bars and meters |
| `--kind-*` | tech tree kinds (research, building, ship, defense, other) |
| `--dip-*`, `--reserved` | diplomacy status and reservations |

Rating badges (`.rating-outstanding`, `-very-good`, `-medium`, `-weak`, `-ice`) are translucent with a coloured
border; keep that style for new status badges.

## Components

| Class | What | Example |
|---|---|---|
| `.page-head` | page title with actions on the right; links in its `<nav>` become pills | most list pages |
| `nav.subnav` | pills for modes of one page; mark the current one with `aria-current="page"` | pasted texts, highscore |
| `.stats` with `article` or `a.tile` | key figures; a tile may link, with `.icon`, `.num`, `.sub` | start page, universe |
| `.stats.compact` | the same, two small figures in a row on phones, when something more important follows | universe |
| `.panel` with `.rows` | card with a header and a list of rows (`.main`, `.end`) | start page |
| `{% icon "name" %}` | line icon from `icons.svg` in the colour and size of the text; with a label (`{% icon "flask" "Forschung" %}`) it says something, without one it is decoration. `kind_symbol` names the icon of a tech item kind | everywhere |
| `.tasks` | list of things to do: `.mark` (icon), `.main` (text with a `small` line below), `.end` (time or button); `.alarm`, `.soon` and `.kind-*` colour the mark | start page, plans |
| `.blank` | an empty page or panel: icon, what it is for, what to do next | plans, team goals |
| `details.help` | an explanation behind its first sentence: `<summary>` one sentence, `<p>` the rest; adds "mehr" | most list pages |
| `.small-button` (`.primary`) | small button in a row or next to a title; at most one `.primary` per card | plans, team goals |
| `details.more` | menu behind a small button, for rare actions; closes on Esc and on a click elsewhere | plan page |
| `.tag` (`.on`, `.go`, `.warn`) | small state in words: belongs to you, good, look here | plans, team goals |
| `{% ring percent %}` (`big`, `mini`, `late`) | progress ring with the percentage inside | start page, plans |
| `{% avatar user %}` (`done`) | round mark with the first letters of a member, always in the same colour | team goals |
| `.search-row` | one wide field with its button; `data-search="placeholder"` on a long select adds a field to filter it | path planner |
| `data-tip`, `data-tip-more` | tooltip on hover and focus for a mark in a picture | timeline |
| `.orb` (`.big`, `.mini`) with `t-<planet type slug>` | planet sphere coloured by type | start page, planet page, scan list |
| `.meter` (`.iron`, `.chem`, `.ice`, `.life`) | labelled bar, full width = 200 %, a line marks 100 % | planet page |
| `.cellbar` | small bar under a number in a table cell, `style="--v: <percent>"`; `.pct` scales to 100 % | scan list, statistics |
| `.facts` / `.fact` (`.wide`) | small boxes with a label and a value | tech item page, planet page |
| `.chips` / `.chip` | small tags, e.g. costs | tech tree |
| `form.filters` | filter fields in one compact row inside a card; wrap a checkbox as `<label class="check">{{ field }} {{ field.label }}</label>`; a link at the end (e.g. "zurücksetzen") becomes a small pill on the right | scan list, players, tech tree |
| `details.dropdown.ticks` | fold-out list of checkboxes inside `form.filters`; `data-ticks="<label>"` keeps the number in the summary | scan list ("Muss", "Ohne") |
| `dialog.palette` (`.peek`) | dialog on top of a page: the search, and with `.peek` the short info on a system | map of all galaxies |
| `.tools-row` | row of small disclosures (`<details>` with a pill summary) and saved filters; an open one takes the full width | scan list |
| `.admin-actions` | card with admin buttons of a detail page | pasted text |

Values for `--v` must be plain numbers: use `|floatformat:'0u'` (no localisation) in templates.

Every page works without JavaScript: `app.js` and `planning.js` only add comfort (search dialog,
fields to filter a long select, dragging goals). What they add is hidden until the script runs.

Phones: see [mobile.md](mobile.md).

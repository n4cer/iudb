# Planning: build plans and team goals

The area "Planung" (`/ausbauplan/`, app `planning`) answers two questions: *What do I do next, and
when am I done?* and *What do we want to reach together, and who takes care of it?* This page
explains what the pages show and how the dates come about.

## Build plans ("Meine Planung")

A plan is an ordered list of goals: a research, "20 × Mine auf 3:42:3", a storage of level 5, ten
ships. The number is the wanted total, not what is added. Only the goals are stored. Everything else
is worked out on every view from the tech tree and the member's newest pasted pages, so a plan
ticks itself off.

- **Prerequisites** are added in front of the first goal that needs them. A required building has to
  stand on the same planet, except for research and for buildings allowed once per player.
- **One plan is active.** The start page, the overview for the leaders and the team goals look at it.
  Other plans are for comparing: copy one ("Kopieren und variieren"), change the order and compare
  the dates.
- **A template** ("Als Vorlage teilen") shows its goals to all members, without planets and progress.
  Whoever takes it over gets a plan of their own.
- **A new start** ("Neustart") plans from nothing with neutral costs. It has no dates and is never
  active.
- **"in meinen Plan"** on a tech item, in the path planner and at a team goal adds to the active plan.

### Milestones ("Meilensteine")

A milestone is a big aim on the way, e.g. "Erste Kolonie": a name, some goals of the plan and, if wanted, a
date. It is reached when all its goals are. A goal belongs to one milestone at most; prerequisites need none,
because the plan adds them anyway. The page shows when each milestone is reached, what takes the longest on
the way, and whether that is in time. The order of the milestones is their priority, which is separate from
the order of the goals. Copying an own plan copies its milestones; a template neither shows nor passes them on.

**"Weg optimieren"** (`planning/optimize.py`) looks for an order of the goals that reaches the milestones
sooner. The suggestions under "Was bremst?" only look at the end of the whole plan and change one thing; this
changes the whole order, and it knows what matters most.

- Only the order changes, no goals are added or dropped. What is done or under construction stays in place.
- An hour for one milestone is worth four hours for the next one. The end of the plan and the other goals
  count a little, so that nothing is put off for no reason. A wished date is shown, but not part of the search.
- An order does not count if more would have to be delivered by others, a goal loses its date, or there are
  more warnings about consumption or storage.
- It searches for at most 8 seconds: first the goals of the milestone at the front and before them what
  helps, then moving single goals. The result is good, not always the best, and may differ between runs.
- Transports are left out while searching, but the comparison of before and after includes them.
- Nothing is stored before the member accepts the new order. The page also says what comes later for it.

Extra buildings that would speed things up are not tried: the game data does not say how much room houses
bring, so iudb cannot tell whether there are enough inhabitants for, say, twenty more laboratories.

### How the dates come about

`planning/forecast.py` builds a schedule from now on. What it knows of the game:

- Research runs one after the other, with the member's research points per hour, after the one that is
  running (`techtree.MemberResearch`, from the research response, the sidebar of almost every copied page or the research overview).
  It ends when the game says; the overview names no time, so iudb then counts all its points from that
  page on. Once the time is up it counts as done until a newer page says otherwise.
- A planet builds one building after the other, after what is in its queue already. The number of
  build slots only says how many orders may wait.
- Ships are built next to that, as many at a time as the yards of the planet have slots.
- A step is paid when it starts, and its requirements have to be finished by then.

Build queues and the buildings of a planet come from the game API (userscript) or from copies of the start
page and the buildings page (`ingest/parsers/build_queue.py`, `building_info.py`). A copy shows no hidden
buildings (`MemberPlanet.buildings_hidden`): what the member owns, but no planet lists, then counts as
there, and a goal with buildings as prerequisites names the gap. An order of the queue counts as built once
its time is up, also after a newer queue no longer shows it, until the next building list of the planet.

What it assumes:

- The stock has grown since the last pasted page, for at most 72 hours and up to the storage.
- Production stays as it is and grows by what is under construction and what the plan builds (`techtree/effects.py` reads the base values
  from the effect texts of the buildings, `planning/production.py` applies what is special about the planet
  and the member, see below).
- Resources of all planets count together: they are sent where they are needed.
- What a member does not produce at all is delivered in time. The page names the amounts.

The order of the goals is their priority. A later goal may start earlier if it is in nobody's way,
but it never takes resources an earlier one is waiting for.

Left out, because the rules are not known well enough: costs that rise with the number of a
building, effects of nebulae and satisfaction on production, and population growth. A storage that is
too small and missing inhabitants are named as a hint.

**What a new building brings** on a planet, checked against the production the game reports (2027-01-02):

| What | Factor |
|---|---|
| Iron, chemicals, ice | density of the planet (174 % iron: 1.74), and the government ("+10 % Rohstoffproduktion") |
| Ice of the "Mondbergwerk" | none, the same on every planet |
| Conversions | the government ("+5 % Umwandlungsproduktion"), input and output alike |
| Research points | the government ("+15 % Forschungspunkte"), and each finished research or building with "forschung prozent" (Internet, Universität, planetarer Supercomputer); they multiply each other |
| Energy, upkeep | none |

The government's effects come from a pasted "Staatsform" page. Only the game API tells the densities of an own
planet; if the newest data is a copied page, an older response counts, then the last geo scan, otherwise
100 %. A plan that adds something with "forschung prozent" gets faster from its end on. That the ice density
falls while a planet is mined is left out: it lost 2 to 5 points on homeworlds in the first weeks.

**What is under construction** counts from its end on: buildings in the build queues and a running research with
"forschung prozent". A building that was finished after the newest data of its planet was sent counts at once,
as the reported production does not have it yet. The running research ends sooner if a laboratory is finished
before it.

**More laboratories bring less.** From certain amounts of research points on, a new laboratory brings fewer, e.g.
the "kleines Forschungslabor" 25 and from 500 on 15. What counts are the points of all planets together without
bonuses; they are worked out from the reported points. The thresholds come from the game API (attribute
`research_tiers` of the building); without them each laboratory brings the same. Laboratories of a plan count in the
order of the plan, and the suggestions use the same rule.

**Conversions** run as far as the member sets them in the game ("Umwandlung"), always two to one:

| From | To | Energy per unit | Buildings |
|---|---|---|---|
| 2 Eisen | 1 Stahl | 0.5 (page of the small steel works) | steel works |
| 2 Eis | 1 Wasser | 0.5 (game API) | Tauchsieder MK4, Wasserwerk, Eisschmelzanlage |
| 2 Stahl | 1 VV4A | none, but fixed upkeep of the building | rolling mills ("Walzwerk") |

The plan is worked out with and without the new buildings of each kind running, and the schedule that
finishes soonest counts; a hint names the amounts to set. A new conversion only takes what is produced and
not reserved for an earlier goal, so it may run at a lower load. What the existing buildings make is in
the reported production, and stays as it is. If a resource would have to be delivered otherwise, making it
comes before the earlier date, unless the plan then takes longer than a year.

"Was bremst?" follows the schedule back from its end: how much of the time goes into building, into
research and into waiting for which resource. The suggestions below it are tried out, not guessed:
the plan is worked out again with one change (a goal moved to the front, some more mines, everything
missing delivered), and only what saves at least three hours and three percent is shown.

A plan that counts on deliveries, because the member does not produce a resource at all, gets another kind
of suggestion: "Stell VV4A selbst her", with the building, what need not be delivered any more, and how long
the plan takes then. It is shown if own production covers at least 90 percent and the plan does not take
more than twice as long (or 14 days longer). What the building itself needs first is added as usual.

### Resources per planet ("Rohstoffe je Planet")

The dates count the resources of all planets together, but the planet that builds has to have them.
`planning/supply.py` compares what each planet needs for its next orders (what starts within 24 hours, at
least one) with its own stock and production, and names

- which own planet can send what is lacking, now or as soon as it has produced it: one with a suitable ship
  first, then one that can send everything, then the quickest; what a planet needs for its own next orders
  stays there;
- when the transport has to leave at the latest, with which ships, and how long it flies;
- what is part of an open order for this planet already;
- the rest, with a link to an order form that is filled in for this planet.

`logistics/transport.py` works out the flights from the ships in the fleet overview, their cargo space
(`logistics/calculator.py`) and `fleet/flight_time.py`, plus 5 minutes for unloading. A ship flies for one
planet at a time and has to be home again first, also if it is in the air now. If all ships together have
too little room, they fly several times.

If the resources cannot be there in time, the order waits for the transport, and the dates of the plan move
(`forecast.hold`). This is worked out for the next orders only; for later ones there is time to send things
early. Cargo in the air counts from when it is unloaded. No flight time is added for

- what others deliver, and what is ordered: it counts as in time;
- planets without a known suitable ship, and flights to another galaxy: the page says that the time is unknown;
- research, because the pages do not show which planet pays for it.

The suggestions compare plans without flight times on both sides.

For what no own planet has, `planning/helpers.py` names who could help:

- open offers of other members, with a link to claim them and the flight time of the provider's ships; the same
  galaxy and the shortest flight first; a claimed offer counts like an order;
- up to three members per resource with something in stock, with the flight time of their own ships. Left
  out are members who are absent today, stocks older than 72 hours, what is offered or promised already, and
  what the member needs for the next orders of their own active plan.

All members see the stocks on the economy page anyway, but plans are private. So the page names only the
amount that is of use here, not how much a member keeps or what for. It is a hint: nothing is reserved,
nobody is notified, and the dates do not change.

## Team goals ("Teamziele")

A team goal is something the alliance wants to reach together, e.g. "Erste Kolonien" until the end
of January. It consists of parts, and each part is for

| Für wen | Meaning | Reached when |
|---|---|---|
| Jeder | every member needs it | all have it |
| Einige | a number of members take it on | that many have it |
| Alle zusammen | the sum of the alliance counts, e.g. 200 transporters | the sum is there |

- **Taking on a part** ("Ich übernehme das") puts it on the member's active plan. For "Alle zusammen"
  members say how many they want to have in the end.
- **Dates** come from the active plans: when the last member, the last of the wanted number, or the
  sum gets there. A part nobody has planned has no date.
- **A reached part is done for everybody.** If two members were wanted and two have it, or the sum is
  there, it leaves the lists of all others who took it on.
- **Own goals become part of it:** "Eigenes Ziel beitragen" adds a goal of the active plan to the
  team goal. If several members bring the same one, they share a part.
- **From plans to a team goal:** leaders see under "Mitgliederpläne" what is planned by whom, tick
  several goals and turn them into one team goal. Whoever plans a part already takes part at once.
- **"Bedarf"** adds up what all members lack for their parts, and names who has something to spare.

Progress comes from the pasted pages. Who does not paste can tick a part off by hand.

## Who may do what

| | Guests | Members | HC, HP, admins |
|---|---|---|---|
| Own plans, templates | no | yes | yes |
| Plans of others | no | templates only | yes, read-only |
| See team goals, take on parts, contribute | no | yes | yes |
| Create, change and close team goals, assign others | no | no | yes |
| "Mitgliederpläne", "Bedarf" | no | no | yes |

The MCP tools `build_plans`, `team_goals` and `team_need` read the same with the same rights (see
[mcp.md](mcp.md)). If the settings allow assistants to write, `add_plan_goal`, `take_team_part` and
`release_team_part` change the member's own plan and own parts, never those of others; `change_plan_goal`,
`move_plan_goal`, `remove_plan_goal` and `set_plan_order` do so with the goals of any of the member's own
plans, and `add_milestone`, `change_milestone` and `remove_milestone` with its milestones. `optimize_plan`
works out a better order for an own plan without storing it, like the page.

from collections import Counter
from datetime import datetime, timedelta

from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from ingest.handlers import Outcome, handles

from .models import (
    Construction,
    Cost,
    CostFactor,
    Government,
    MemberGovernment,
    MemberPlanet,
    MemberResearch,
    OwnedTech,
    PlanetBuilding,
    Requirement,
    Resource,
    TechItem,
    TechItemRevision,
)
from .unchanged import apply_values, details_outdated, factor_values, has_details, is_outdated


def _sync_owned(user, item, owned: bool | None, paste, count: int | None = None) -> None:
    """Sync the "owned" mark (and building count) of the submitting member.

    A mark is only removed if the text is newer than the mark, and a count only replaced by a
    newer one, so ``reparse`` of an old text does not undo newer progress.
    """
    if user is None or owned is None:
        return
    mark = OwnedTech.objects.filter(user=user, item=item).first()
    if owned and mark is None:
        mark = OwnedTech.objects.create(user=user, item=item)
    elif not owned and mark is not None and mark.updated_at < paste.submitted_at:
        mark.delete()
        return
    if mark is None or count is None:
        return
    if mark.counted_at is None or mark.counted_at <= paste.submitted_at:
        if (mark.count, mark.counted_at) != (count, paste.submitted_at):
            mark.count, mark.counted_at = count, paste.submitted_at
            mark.save(update_fields=["count", "counted_at", "updated_at"])


def _sync_cost_factor(user, item, factor: dict | None, paste) -> None:
    """Store the submitting member's personal cost factor; an older paste does not replace a newer one."""
    if user is None or not factor:
        return
    row = CostFactor.objects.filter(user=user, item=item).first()
    if row is not None and row.observed_at > paste.submitted_at:
        return
    values = {**factor_values(factor), "observed_at": paste.submitted_at, "paste": paste}
    if row is None:
        CostFactor.objects.create(user=user, item=item, **values)
    elif any(getattr(row, key) != value for key, value in values.items()):
        for key, value in values.items():
            setattr(row, key, value)
        row.save()


def _delete_orphan_placeholders(ids: set[int]) -> None:
    """Delete placeholders nothing refers to any more.

    Placeholders only exist because a page named them; when a corrected parse no longer
    names them (e.g. "Forschung abgeschlossen" misread as an unlock), they would linger.
    """
    for candidate in TechItem.objects.filter(pk__in=ids, is_placeholder=True):
        if (
            Requirement.objects.filter(item=candidate).exists()
            or Requirement.objects.filter(requires=candidate).exists()
            or Requirement.objects.filter(alternatives=candidate).exists()
            or OwnedTech.objects.filter(item=candidate).exists()
            or MemberResearch.objects.filter(item=candidate).exists()
            or candidate.costs.exists()
        ):
            continue
        candidate.delete()


def _replace_statements(item: TechItem, data: dict) -> None:
    """Replace this page's statements (requirements and unlocks).

    The building list contains no requirements: then the known ones are kept. Only the game API
    names alternatives (an entry with an "alternatives" list); a page without them keeps those
    known for the same requirement, so text and API do not undo each other.
    """
    dropped: set[int] = set()
    known_alternatives: dict[int, list[int]] = {}  # requires_id -> alternative ids
    if data.get("requires_known", True):
        statements = Requirement.objects.filter(origin=item).prefetch_related("alternatives")
        for statement in statements:
            dropped.update((statement.item_id, statement.requires_id))
            alternatives = [alternative.pk for alternative in statement.alternatives.all()]
            dropped.update(alternatives)
            if statement.item_id == item.pk:
                known_alternatives[statement.requires_id] = alternatives
        statements.delete()
    for entry in data.get("requires", []):
        required = TechItem.get_or_placeholder(entry["name"], entry.get("kind"), entry.get("game_id", ""))
        if required.pk == item.pk:
            continue
        statement, _ = Requirement.objects.get_or_create(
            item=item, requires=required, origin=item, defaults={"min_level": entry.get("level")}
        )
        if "alternatives" in entry:
            alternatives = [
                TechItem.get_or_placeholder(alt["name"], alt.get("kind"), alt.get("game_id", "")).pk
                for alt in entry["alternatives"]
            ]
        else:
            alternatives = known_alternatives.get(required.pk, [])
        statement.alternatives.set([pk for pk in alternatives if pk not in (item.pk, required.pk)])
    for entry in data.get("enables", []):
        enabled = TechItem.get_or_placeholder(entry["name"], entry.get("kind"), entry.get("game_id", ""))
        if enabled.pk == item.pk:
            continue
        # a page lists what this item only stands in for as an unlock too: not a requirement
        if Requirement.objects.filter(item=enabled, alternatives=item).exists():
            continue
        Requirement.objects.get_or_create(item=enabled, requires=item, origin=item)
    _delete_orphan_placeholders(dropped - {item.pk})


def _snapshot(item: TechItem) -> dict:
    return {
        "kind": item.kind,
        "category": item.category,
        "fp": item.fp,
        "duration": item.duration,
        "costs": {c.resource.name: c.amount for c in item.costs.select_related("resource")},
        "requires": sorted(
            f"{r.requires.name}{f' ({r.min_level})' if r.min_level else ''}"
            + "".join(f" oder {name}" for name in sorted(a.name for a in r.alternatives.all()))
            for r in item.requirements.filter(origin=item).select_related("requires").prefetch_related("alternatives")
        ),
        "enables": sorted(r.item.name for r in Requirement.objects.filter(origin=item, requires=item)),
        # scalar values only; the level table would clutter the history
        **{
            f"attr_{key}": value
            for key, value in sorted(item.attributes.items())
            if not isinstance(value, (list, dict)) and key != "api_import"
        },
    }


def _merge_placeholder(source: TechItem, target: TechItem) -> None:
    """Move everything that refers to the placeholder ``source`` to ``target`` and delete it."""
    for statement in Requirement.objects.filter(alternatives=source):
        statement.alternatives.remove(source)
        if target.pk not in (statement.item_id, statement.requires_id):
            statement.alternatives.add(target)
    for statement in Requirement.objects.filter(Q(item=source) | Q(requires=source) | Q(origin=source)):
        ends = {
            name: target if getattr(statement, f"{name}_id") == source.pk else getattr(statement, name)
            for name in ("item", "requires", "origin")
        }
        if ends["item"].pk != ends["requires"].pk:
            moved, _ = Requirement.objects.get_or_create(**ends, defaults={"min_level": statement.min_level})
            moved.alternatives.add(
                *[a for a in statement.alternatives.all() if a.pk not in (moved.item_id, moved.requires_id)]
            )
        statement.delete()
    for mark in OwnedTech.objects.filter(item=source):
        OwnedTech.objects.get_or_create(user=mark.user, item=target)
        mark.delete()
    MemberResearch.objects.filter(item=source).update(item=target)
    for row in CostFactor.objects.filter(item=source):
        if not CostFactor.objects.filter(user=row.user, item=target).exists():
            row.item = target
            row.save(update_fields=["item"])
    source.delete()


def _locate(name: str, kind: str | None, game_id: str) -> TechItem | None:
    """Find the stored item for a page.

    An API import may first create a placeholder named after the game id (only the id was
    known) while a pasted page already created the item under its display name. Once the
    display name is known, the placeholder is merged into the named item.
    """
    item = TechItem.find(name, kind, game_id)
    if game_id and item is not None and item.game_id == game_id and item.is_placeholder:
        named = TechItem.find(name, kind)
        if named is not None and named.pk != item.pk and not named.game_id:
            _merge_placeholder(item, named)
            return named
    return item


@handles("tech_item")
def save_tech_item(record, paste):
    data = record.data
    name = data["name"].strip()
    kind = data.get("kind") or None
    game_id = data.get("game_id", "")
    item = _locate(name, kind, game_id)
    created = item is None
    if created:
        item = TechItem(name=name[:150], slug=TechItem.free_slug(name, kind))
    before = {} if created or item.is_placeholder else _snapshot(item)

    if item.is_placeholder and not created and item.slug not in TechItem.slug_candidates(name, kind):
        # placeholder named after the game id or an internal name ("universitaet")
        item.slug = TechItem.free_slug(name, kind)
    when = paste.submitted_at
    outdated, old_details = is_outdated(item, when), details_outdated(item, when)
    skip_costs = apply_values(item, data, has_costs=not created and item.costs.exists(), when=when)
    item.is_placeholder = False
    if not outdated:
        item.source_paste, item.last_confirmed = paste, when
    if has_details(data) and not old_details:
        item.details_at = when
    item.save()

    if data.get("costs") and not skip_costs:
        item.costs.all().delete()
        for raw_name, amount in data["costs"].items():
            resource = Resource.for_name(raw_name)
            Cost.objects.update_or_create(item=item, resource=resource, defaults={"amount": amount})

    _sync_owned(paste.submitted_by, item, data.get("owned"), paste, data.get("owned_count"))
    _sync_cost_factor(paste.submitted_by, item, data.get("cost_factor"), paste)

    if not old_details:
        _replace_statements(item, data)

    after = _snapshot(item)
    changes = {
        key: {"vorher": before.get(key), "nachher": value}
        for key, value in after.items()
        if before and before.get(key) != value
    }
    if created or not before:
        TechItemRevision.objects.create(item=item, paste=paste, changes={"neu": True})
        return Outcome("created", "", item.get_absolute_url())
    if changes:
        TechItemRevision.objects.create(item=item, paste=paste, changes=changes)
        return Outcome("updated", "geändert: " + ", ".join(changes), item.get_absolute_url())
    return Outcome("unchanged", "", item.get_absolute_url())


def _sync_research(user, item, values: dict, paste) -> str:
    """Store what the member is researching (``item`` None: nothing), unless a newer page is known.
    Returns the status for the outcome."""
    row = MemberResearch.objects.filter(user=user).first()
    if row is not None and row.observed_at > paste.submitted_at:
        return "unchanged"
    fields = ("name", "started_at", "points", "points_needed", "fp_per_hour", "completes_at")
    values = {**dict.fromkeys(fields), **values, "name": item.name if item else ""}
    created, row = row is None, row or MemberResearch(user=user)
    changed = created or row.item_id != (item.pk if item else None) or any(getattr(row, f) != values[f] for f in fields)
    row.item, row.observed_at, row.paste = item, paste.submitted_at, paste
    for key in fields:
        setattr(row, key, values[key])
    row.save()
    return "created" if created else "updated" if changed else "unchanged"


def _sync_named_research(user, item, paste) -> None:
    """A page that only names the running research: times known for the same one are kept."""
    row = MemberResearch.objects.filter(user=user, item=item).first()
    values = {}
    if row is not None and (row.completes_at is None or row.completes_at > paste.submitted_at):
        kept = ("started_at", "points", "points_needed", "fp_per_hour", "completes_at")
        values = {key: getattr(row, key) for key in kept}
    _sync_research(user, item, values, paste)


def _finish_research(user, item, paste) -> None:
    """A copied page names only what runs now (``item``). The research before it is done if its time
    was up; the research list of the game says so itself."""
    last = MemberResearch.objects.filter(user=user, item__isnull=False).select_related("item").first()
    end = last.ends_at() if last and last.item != item else None
    if end is not None and last.observed_at < end <= paste.submitted_at:
        _sync_owned(user, last.item, True, paste)


@handles("research_status")
def save_research_status(record, paste):
    """The running research of the member (game API, sidebar or start page)."""
    user, data = paste.submitted_by, record.data
    if user is None:
        return Outcome("skipped", "Ohne Mitglied nicht zuzuordnen.")
    if not data["name"]:
        if data.get("from_page"):
            _finish_research(user, None, paste)
        return Outcome(_sync_research(user, None, {}, paste), "Gerade läuft keine Forschung.")
    item = TechItem.get_or_placeholder(data["name"], TechItem.Kind.RESEARCH, data.get("game_id", ""))
    if data.get("from_page"):
        _finish_research(user, item, paste)
    values = {key: value for key, value in data.items() if key not in ("name", "game_id", "from_page")}
    return Outcome(_sync_research(user, item, values, paste), item.name, item.get_absolute_url())


@handles("research_overview")
def save_research_overview(record, paste):
    created = categorized = done = 0
    for entry in record.data["items"]:
        item = TechItem.find(entry["name"], TechItem.Kind.RESEARCH)
        if item is None:
            item = TechItem.get_or_placeholder(entry["name"], TechItem.Kind.RESEARCH)
            created += 1
        changed = []
        if entry.get("category") and not item.category:
            item.category = entry["category"][:100]
            changed.append("category")
        if entry.get("evo") is not None and "evo" not in item.attributes:
            item.attributes = {**item.attributes, "evo": entry["evo"]}
            changed.append("attributes")
        if changed:
            item.save(update_fields=changed)
            categorized += 1
        if entry.get("status") is not None:
            is_done = entry["status"] == "done"
            done += is_done
            _sync_owned(paste.submitted_by, item, is_done, paste)
            if entry["status"] == "running" and paste.submitted_by:
                _sync_named_research(paste.submitted_by, item, paste)
    message = f"{done} als erforscht markiert"
    if created:
        message += f", {created} neu im Techtree (ohne Details)"
    if categorized:
        message += f", {categorized} ergänzt"
    return Outcome("updated" if created or categorized or done else "unchanged", message, "/techtree/")


@handles("government")
def save_government(record, paste):
    """Government catalogue (same for everyone) and the submitter's own choice."""
    data = record.data
    url = reverse("governments")
    for entry in data.get("governments") or []:
        government = Government.objects.filter(key=entry["key"]).first()
        if government is not None and government.updated_at and government.updated_at > paste.submitted_at:
            continue  # an older page must not undo newer effects (game patch)
        values = {
            "name": entry["name"][:100],
            "summary": (entry.get("summary") or "")[:200],
            "effects": entry.get("effects") or [],
            "updated_at": paste.submitted_at,
        }
        if government is None:
            Government.objects.create(key=entry["key"][:50], **values)
        elif any(getattr(government, key) != value for key, value in values.items()):
            Government.objects.filter(pk=government.pk).update(**values)

    user = paste.submitted_by
    chosen = Government.objects.filter(key=data.get("chosen")).first()
    if user is None or chosen is None:
        return Outcome("skipped", "Gewählte Staatsform nicht zuzuordnen.", url)
    mark = MemberGovernment.objects.filter(user=user).first()
    if mark is not None and mark.observed_at > paste.submitted_at:
        return Outcome("unchanged", "Neuere Angabe zur Staatsform vorhanden.", url)
    if mark is None:
        MemberGovernment.objects.create(user=user, government=chosen, observed_at=paste.submitted_at, paste=paste)
        return Outcome("created", f"Staatsform {chosen.name}", url)
    changed = mark.government_id != chosen.pk
    mark.government, mark.observed_at, mark.paste = chosen, paste.submitted_at, paste
    mark.save()
    return Outcome("updated" if changed else "unchanged", f"Staatsform {chosen.name}", url)


# --- build queues and buildings per planet (game API) ------------------------------------------


OTHER_MEMBERS_PLANET = (
    "Nicht übernommen: Der Planet gehört schon einem anderen Mitglied. War im Spiel ein anderes Konto offen? "
    "Hat der Planet den Besitzer gewechselt, öffne die Startseite des Spiels mit deinem eigenen Konto."
)


def _of_another_member(user, planets) -> bool:
    """Whether a page shows the account of another member: it has planets of theirs, none of ``user``.

    ``planets`` are pairs of game id and coordinates, either may be None. Only planets with known
    coordinates count: those come from the member's own list of planets, not from a single page. One
    own planet in a list proves the account, so a planet that changed hands is accepted there."""
    where = Q()
    for game_id, coords in planets:
        if game_id:
            where |= Q(game_id=game_id)
        if coords:
            galaxy, system, position = coords
            where |= Q(galaxy=galaxy, system=system, position=position)
    if not where:
        return False
    known = MemberPlanet.objects.filter(where, galaxy__isnull=False, user__is_active=True)
    owners = set(known.order_by().values_list("user_id", flat=True))
    return bool(owners) and user.pk not in owners


def _planet_by_id(user, game_id: int, coords=None) -> MemberPlanet:
    """The planet with this id in the game. What copied pages told about the same coordinates
    becomes part of it: they do not name the id."""
    planet = MemberPlanet.objects.filter(user=user, game_id=game_id).first()
    if coords:
        galaxy, system, position = coords
        copied = MemberPlanet.objects.filter(
            user=user, game_id=None, galaxy=galaxy, system=system, position=position
        ).first()
        if copied is not None and planet is None:
            copied.game_id = game_id
            copied.save(update_fields=["game_id"])
            return copied
        if copied is not None:
            _take_over(copied, planet)
    return planet or MemberPlanet.objects.create(user=user, game_id=game_id)


def _take_over(copied: MemberPlanet, planet: MemberPlanet) -> None:
    """Move the newer queue and buildings of ``copied`` to ``planet`` and delete ``copied``."""
    if copied.queue_seen_at and (not planet.queue_seen_at or planet.queue_seen_at < copied.queue_seen_at):
        planet.constructions.all().delete()
        copied.constructions.update(planet=planet)
        planet.queue_seen_at = copied.queue_seen_at
    if copied.buildings_seen_at and (
        not planet.buildings_seen_at or planet.buildings_seen_at < copied.buildings_seen_at
    ):
        planet.buildings.all().delete()
        copied.buildings.update(planet=planet)
        planet.buildings_seen_at, planet.buildings_hidden = copied.buildings_seen_at, copied.buildings_hidden
    planet.save()
    copied.delete()


def _planet_of_page(user, entry: dict, when: datetime) -> MemberPlanet | None:
    """The planet a copied page is about: by its coordinates, else by a name only one planet has. A
    page that names no planet is matched by the production in its sidebar."""
    known = MemberPlanet.objects.filter(user=user)
    if not entry["coords"] and entry.get("sidebar"):
        # imported here to keep the apps' import graph flat: economy builds on techtree
        from economy.handlers import planet_by_production

        if match := planet_by_production(entry["sidebar"], user, when):
            entry = {**entry, "coords": match[0], "name": match[1]}
    if entry["coords"]:
        galaxy, system, position = entry["coords"]
        where = {"galaxy": galaxy, "system": system, "position": position}
        found = known.filter(**where).order_by("-game_id").first()
        return found or MemberPlanet(user=user, name=entry["name"], **where)
    named = list(known.filter(name__iexact=entry["name"])[:2]) if entry["name"] else []
    return named[0] if len(named) == 1 else None


def _building(game_id: str, name: str):
    return TechItem.find(name, TechItem.Kind.BUILDING, game_id)


def _first_seen(planet, buildings, when) -> list:
    """For each queue entry the time of the report that first had it, None if unknown.

    Orders are compared with the planet's previous report by the game's order id, so a waiting
    order that has started since is not new. Without a previous report, or without ids in it,
    nothing can be said. Call it before the planet's queue is replaced."""
    if planet.queue_seen_at is None:
        return [None] * len(buildings)
    # without the finished orders that are only kept for counting
    queue = planet.constructions.exclude(completes_at__lte=planet.queue_seen_at)
    previous = {c.order_id: c.first_seen_at for c in queue}
    if None in previous:
        return [None] * len(buildings)
    return [previous.get(b["order_id"], when) if b["order_id"] else None for b in buildings]


def _replace_queue(planet: MemberPlanet, orders: list[Construction], when: datetime) -> None:
    """Store ``orders`` as the queue seen at ``when``. Orders that were finished by then and are not in
    the building list yet stay, so the building counts until the next list (``planning.holdings``)."""
    kept = []
    if planet.buildings_seen_at:
        finished = planet.constructions.filter(completes_at__lte=when, completes_at__gt=planet.buildings_seen_at)
        kept = [entry.pk for entry in finished if not any(_same_order(entry, o.name, o.completes_at) for o in orders)]
    planet.constructions.exclude(pk__in=kept).delete()
    for order in orders:
        order.planet = planet
    Construction.objects.bulk_create(orders)


def _same_order(entry: Construction, name: str, end: datetime | None) -> bool:
    """Whether a stored order is the one a page shows; pages tell the end to the minute."""
    return bool(
        entry.name.casefold() == name.casefold()
        and entry.completes_at
        and end
        and abs(entry.completes_at - end) < timedelta(minutes=3)
    )


def _ship_orders(orders: list[dict]) -> list[dict]:
    """The ship orders with the names of ship and yard as in the tech tree."""
    named = []
    for order in orders:
        yard = _building(order["yard"], order["yard"].replace("_", " ")) if order["yard"] else None
        yard_name = yard.name if yard else order["yard"].replace("_", " ").capitalize()
        name = TechItem.find_ship(order["name"], order["game_id"])[0]
        named.append({**order, "name": name, "yard_name": yard_name})
    return named


@handles("construction_status")
def save_construction_status(record, paste):
    """Name, coordinates, slots and build queue of each own planet of the member. A planet's
    queue is replaced only by a newer response, so ``reparse`` of an old one changes nothing."""
    user = paste.submitted_by
    if user is None:
        return Outcome("skipped", "Ohne Mitglied nicht zuzuordnen.")
    if _of_another_member(user, [(entry["game_id"], entry["coords"]) for entry in record.data["planets"]]):
        return Outcome("skipped", OTHER_MEMBERS_PLANET, reverse("member_constructions"))
    when = paste.submitted_at
    updated = building = ships = 0
    for entry in record.data["planets"]:
        planet = _planet_by_id(user, entry["game_id"], entry["coords"])
        if planet.queue_seen_at and planet.queue_seen_at > when:
            continue
        planet.name = entry["name"] or planet.name
        if entry["coords"]:
            planet.galaxy, planet.system, planet.position = entry["coords"]
        if entry["slots"] is not None:
            planet.slots = entry["slots"]
        first_seen = _first_seen(planet, entry["buildings"], when)
        planet.queue_seen_at, planet.queue_ships = when, _ship_orders(entry["ships"])
        planet.save()
        orders = [
            Construction(
                order_id=b["order_id"],
                item=_building(b["game_id"], b["name"]),
                game_id=b["game_id"][:100],
                name=b["name"],
                level=b["level"],
                started_at=b["started_at"],
                completes_at=b["completes_at"],
                cancellable=b["cancellable"],
                refund=b["refund"],
                first_seen_at=seen,
            )
            for b, seen in zip(entry["buildings"], first_seen, strict=True)
        ]
        _replace_queue(planet, orders, when)
        updated += 1
        building += len(entry["buildings"])
        ships += sum(len(order["running"]) + order["waiting"] for order in entry["ships"])
    if not updated:
        return Outcome("unchanged", "Neuere Bauschleifen vorhanden.", reverse("member_constructions"))
    message = f"{updated} Planeten, {building} Gebäude und {ships} Schiffe im Bau"
    return Outcome("updated", message, reverse("member_constructions"))


@handles("planet_buildings")
def save_planet_buildings(record, paste):
    """The buildings of one own planet, replaced only by a newer response. The planet is known by
    its game id; name and coordinates come with the construction status."""
    user = paste.submitted_by
    if user is None:
        return Outcome("skipped", "Ohne Mitglied nicht zuzuordnen.")
    data = record.data
    when = paste.submitted_at
    if _of_another_member(user, [(data["planet_game_id"], None)]):
        return Outcome("skipped", OTHER_MEMBERS_PLANET, reverse("member_buildings"))
    planet = _planet_by_id(user, data["planet_game_id"])
    if planet.buildings_seen_at and planet.buildings_seen_at > when:
        return Outcome("unchanged", "Neuere Gebäudeliste dieses Planeten vorhanden.", reverse("member_buildings"))
    planet.buildings_seen_at, planet.buildings_hidden = when, 0
    if data["slots"] is not None:
        planet.slots = data["slots"]
    planet.save()
    planet.buildings.all().delete()
    PlanetBuilding.objects.bulk_create(
        PlanetBuilding(
            planet=planet,
            item=_building(b["game_id"], b["name"]),
            game_id=b["game_id"][:100],
            name=b["name"],
            count=b["count"],
            active=b["active"],
            in_progress=b["in_progress"],
            level=b["level"],
        )
        for b in data["buildings"]
    )
    where = planet.name or f"Planet {planet.game_id}"
    total = sum(b["count"] for b in data["buildings"])
    return Outcome("updated", f"{where}: {total} Gebäude", reverse("member_buildings"))


# --- build queues and buildings per planet (copied pages) ---------------------------------------


UNKNOWN_PLANET = (
    "Planet nicht erkannt. Kopier einmal die Startseite des Spiels, dort stehen deine Planeten mit Koordinaten."
)


def _order_end(order: dict, when: datetime) -> datetime | None:
    """When an order is done. The page tells the time left and the clock time, but not when it was
    copied, so the clock time decides unless the page was sent right away. The clock is the one of the
    device: a page sent late makes ``guess`` too late, never too early, so a clock time behind it
    is from a time zone further east."""
    left, clock, date = order["remaining_seconds"], order["clock"], order["date"]
    guess = when + timedelta(seconds=left or 0)
    if clock is None:
        return None if left is None else guess
    local = timezone.localtime(guess)
    days = [(local + timedelta(days=shift)).date() for shift in (-1, 0, 1)]
    if date is not None:
        day, month, year = date
        days = [(year or local.year + shift, month, day) for shift in (-1, 0, 1)]
    else:
        days = [(entry.year, entry.month, entry.day) for entry in days]
    ends = []
    for year, month, day in days:
        try:
            ends.append(timezone.make_aware(datetime(year, month, day, *clock)))
        except ValueError:  # no such day (29 February) or time
            continue
    end = min(ends, key=lambda moment: abs(moment - guess), default=guess)
    while left is not None and end - guess >= timedelta(seconds=90):
        end -= timedelta(hours=1)
    return guess if left is not None and abs(end - guess) < timedelta(seconds=90) else end


def _queue_of_page(planet: MemberPlanet, orders: list[dict], when: datetime) -> list[Construction]:
    """The orders as constructions. One already known from the game API keeps its details."""
    known = list(planet.constructions.all()) if planet.pk else []
    result: list[Construction] = []
    before = None
    for order in orders:
        end = _order_end(order, when)
        same = next((entry for entry in known if _same_order(entry, order["name"], end)), None)
        if same is not None:
            known.remove(same)
            same.pk = None
            entry = same
        else:
            item = _building("", order["name"])
            entry = Construction(
                item=item,
                game_id=(item.game_id or item.slug if item else order["name"])[:100],
                name=order["name"],
                # a waiting order starts when the one before it is done
                started_at=before if order["waiting"] else None,
                completes_at=end,
            )
        before = entry.completes_at
        result.append(entry)
    return result


def _store_queue(planet: MemberPlanet, orders: list[Construction], when: datetime) -> None:
    planet.queue_seen_at = when
    planet.save()
    _replace_queue(planet, orders, when)


@handles("build_queue")
def save_build_queue(record, paste):
    """Build queues of the start page or of the buildings page, replaced only by a newer page. The
    ships in production are not part of it and stay as they are."""
    user, when = paste.submitted_by, paste.submitted_at
    if user is None:
        return Outcome("skipped", "Ohne Mitglied nicht zuzuordnen.")
    url, updated, building, listed = reverse("member_constructions"), 0, 0, set()
    if _of_another_member(user, [(None, entry["coords"]) for entry in record.data["planets"]]):
        return Outcome("skipped", OTHER_MEMBERS_PLANET, url)
    for entry in record.data["planets"]:
        planet = _planet_of_page(user, entry, when)
        if planet is None:
            return Outcome("skipped", UNKNOWN_PLANET, url)
        if planet.pk:
            listed.add(planet.pk)
        if planet.queue_seen_at and planet.queue_seen_at > when:
            continue
        planet.name, planet.slots = entry["name"] or planet.name, entry["slots"]
        orders = _queue_of_page(planet, entry["orders"], when)
        _store_queue(planet, orders, when)
        listed.add(planet.pk)
        updated += 1
        building += len(orders)
    if record.data["complete"]:
        # the start page leaves out planets that build nothing
        idle = MemberPlanet.objects.filter(user=user, galaxy__isnull=False).exclude(pk__in=listed)
        for planet in idle.exclude(queue_seen_at__gt=when):
            _store_queue(planet, [], when)
    if not updated:
        return Outcome("unchanged", "Neuere Bauschleifen vorhanden.", url)
    return Outcome("updated", f"{updated} Planeten, {building} Gebäude im Bau", url)


@handles("planet_building_list")
def save_planet_building_list(record, paste):
    """The buildings of the active planet from a copied buildings page. Types the copy does not show
    keep what is known about them."""
    user, when, data = paste.submitted_by, paste.submitted_at, record.data
    url = reverse("member_buildings")
    if user is None:
        return Outcome("skipped", "Ohne Mitglied nicht zuzuordnen.")
    if _of_another_member(user, [(None, data["coords"])]):
        return Outcome("skipped", OTHER_MEMBERS_PLANET, url)
    planet = _planet_of_page(user, data, when)
    if planet is None:
        return Outcome("skipped", UNKNOWN_PLANET, url)
    if planet.buildings_seen_at and planet.buildings_seen_at > when:
        return Outcome("unchanged", "Neuere Gebäudeliste dieses Planeten vorhanden.", url)
    planet.name = data["name"] or planet.name
    planet.slots = data["slots"] or planet.slots
    planet.save()
    in_queue = Counter(entry.name.casefold() for entry in planet.constructions.exclude(completes_at__lte=when))
    rows, items = {}, set()
    for entry in data["buildings"]:
        item = _building("", entry["name"])
        count, building = entry["count"], in_queue[entry["name"].casefold()]
        if item:
            items.add(item.pk)
        if not count and not building:
            continue
        game_id = (item.game_id or item.slug if item else entry["name"])[:100]
        rows[game_id] = PlanetBuilding(
            planet=planet,
            item=item,
            game_id=game_id,
            name=entry["name"][:150],
            count=count,
            active=count,
            in_progress=building,
            level=entry["level"] or None,
        )
    missing = data["missing"]
    if missing:
        kept = [b for b in planet.buildings.all() if b.item_id not in items and b.game_id not in rows]
        missing = max(missing - len(kept), 0)
        for building in kept:
            building.pk = None
            rows[building.game_id] = building
    planet.buildings.all().delete()
    PlanetBuilding.objects.bulk_create(rows.values())
    planet.buildings_seen_at, planet.buildings_hidden = when, missing
    planet.save()
    total = sum(row.count for row in rows.values())
    message = f"{planet.name or planet.coords}: {total} Gebäude"
    return Outcome("updated", message + (f", {missing} Arten fehlen" if missing else ""), url)

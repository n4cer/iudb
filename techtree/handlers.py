from django.utils import timezone

from ingest.handlers import Outcome, handles

from .models import Cost, OwnedTech, Requirement, Resource, TechItem, TechItemRevision, make_slug


def _sync_owned(user, item, owned: bool | None, paste) -> None:
    """Sync the "owned" mark of the submitting member.

    A mark is only removed if the text is newer than the mark, so ``reparse`` of an
    old text does not undo newer progress.
    """
    if user is None or owned is None:
        return
    mark = OwnedTech.objects.filter(user=user, item=item).first()
    if owned and mark is None:
        OwnedTech.objects.create(user=user, item=item)
    elif not owned and mark is not None and mark.updated_at < paste.submitted_at:
        mark.delete()


def _delete_orphan_placeholders(ids: set[int]) -> None:
    """Delete placeholders nothing refers to any more.

    Placeholders only exist because a page named them; when a corrected parse no longer
    names them (e.g. "Forschung abgeschlossen" misread as an unlock), they would linger.
    """
    for candidate in TechItem.objects.filter(pk__in=ids, is_placeholder=True):
        if (
            Requirement.objects.filter(item=candidate).exists()
            or Requirement.objects.filter(requires=candidate).exists()
            or OwnedTech.objects.filter(item=candidate).exists()
            or candidate.costs.exists()
        ):
            continue
        candidate.delete()


def _replace_statements(item: TechItem, data: dict) -> None:
    """Replace this page's statements (requirements and unlocks).

    The building list contains no requirements: then the known ones are kept.
    """
    dropped: set[int] = set()
    if data.get("requires_known", True):
        statements = Requirement.objects.filter(origin=item)
        for item_id, requires_id in statements.values_list("item_id", "requires_id"):
            dropped.update((item_id, requires_id))
        statements.delete()
    for entry in data.get("requires", []):
        required = TechItem.get_or_placeholder(entry["name"], entry.get("kind"))
        if required.pk != item.pk:
            Requirement.objects.get_or_create(
                item=item, requires=required, origin=item, defaults={"min_level": entry.get("level")}
            )
    for entry in data.get("enables", []):
        enabled = TechItem.get_or_placeholder(entry["name"], entry.get("kind"))
        if enabled.pk != item.pk:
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
            for r in item.requirements.filter(origin=item).select_related("requires")
        ),
        "enables": sorted(r.item.name for r in Requirement.objects.filter(origin=item, requires=item)),
        # scalar values only; the level table would clutter the history
        **{
            f"attr_{key}": value
            for key, value in sorted(item.attributes.items())
            if not isinstance(value, (list, dict))
        },
    }


@handles("tech_item")
def save_tech_item(record, paste):
    data = record.data
    name = data["name"].strip()
    item = TechItem.objects.filter(slug=make_slug(name)).first()
    created = item is None
    if created:
        item = TechItem(name=name[:150], slug=make_slug(name))
    before = {} if created or item.is_placeholder else _snapshot(item)

    item.name = name[:150]  # display name replaces e.g. the internal placeholder name "universitaet"
    item.kind = data.get("kind") or item.kind
    item.category = data.get("category") or item.category
    item.description = data.get("description") or item.description
    item.fp = data.get("fp") if data.get("fp") is not None else item.fp
    # Observed costs (building list) never overwrite costs that are already known.
    tentative = bool(data.get("costs_tentative"))
    skip_costs = tentative and not created and item.costs.exists()
    if not skip_costs:
        item.duration = data.get("duration") or item.duration
    item.effects = data.get("effects") or item.effects
    item.attributes = {**item.attributes, **(data.get("attributes") or {})}
    if data.get("costs") and not skip_costs:
        if tentative:
            item.attributes["costs_observed"] = True
        else:
            item.attributes.pop("costs_observed", None)
    item.is_placeholder = False
    item.source_paste = paste
    item.last_confirmed = timezone.now()
    item.save()

    if data.get("costs") and not skip_costs:
        item.costs.all().delete()
        for raw_name, amount in data["costs"].items():
            resource = Resource.for_name(raw_name)
            Cost.objects.update_or_create(item=item, resource=resource, defaults={"amount": amount})

    _sync_owned(paste.submitted_by, item, data.get("owned"), paste)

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


@handles("research_overview")
def save_research_overview(record, paste):
    created = categorized = done = 0
    for entry in record.data["items"]:
        item = TechItem.objects.filter(slug=make_slug(entry["name"])).first()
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
    message = f"{done} als erforscht markiert"
    if created:
        message += f", {created} neu im Techtree (ohne Details)"
    if categorized:
        message += f", {categorized} ergänzt"
    return Outcome("updated" if created or categorized or done else "unchanged", message, "/techtree/")

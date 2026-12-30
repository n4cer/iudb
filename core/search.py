"""The quick search: one field for pages, coordinates, players, alliances, planets, tech items and plans.

It only finds what the member may open anyway."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from django.db.models import Q
from django.urls import reverse

from core.templatetags.iudb import kind_symbol
from planning.models import BuildPlan, TeamGoal
from scans.models import Planet
from techtree.models import TechItem
from universe.models import Alliance, Occupation, Player

from .navigation import Menu

LIMIT = 6  # hits per group
COORDS = re.compile(r"^(\d{1,3})\s*[:.,/ -]\s*(\d{1,4})(?:\s*[:.,/ -]\s*(\d{1,3}))?$")


@dataclass
class Hit:
    title: str
    url: str
    detail: str = ""
    icon: str = "arrow"


@dataclass
class Group:
    label: str
    hits: list[Hit] = field(default_factory=list)


def _contains(name: str, text: str) -> Q:
    """SQLite ignores the case of plain letters only, so other spellings of "ä" are added by hand."""
    result = Q()
    for variant in {text, text.lower(), text.upper(), text[:1].upper() + text[1:].lower()}:
        result |= Q(**{f"{name}__icontains": variant})
    return result


def _best(rows, text: str, name=lambda row: row.name) -> list:
    """The rows whose name starts with the text first, then by name."""
    wanted = text.casefold()
    return sorted(rows, key=lambda row: (not name(row).casefold().startswith(wanted), name(row).casefold()))[:LIMIT]


def _pages(menu: Menu, text: str) -> list[Hit]:
    words = text.casefold().split()
    found = []
    for entry in menu.everything:
        for item in entry.pages:
            page = item.page
            haystack = f"{page.label} {entry.area.label} {page.words} {page.hint}".casefold()
            if all(word in haystack for word in words):
                rank = 0 if page.label.casefold().startswith(words[0]) else 1 if words[0] in page.words else 2
                found.append((rank, len(found), Hit(page.label, item.url, page.hint, entry.area.icon)))
    return [hit for _, _, hit in sorted(found, key=lambda entry: entry[:2])][:LIMIT]


def _coordinates(text: str) -> list[Hit]:
    match = COORDS.match(text)
    if not match:
        return []
    galaxy, system, position = (int(part) if part else None for part in match.groups())
    hits = []
    if position is not None:
        planet = Planet.objects.filter(galaxy=galaxy, system=system, position=position).first()
        if planet is not None:
            hits.append(Hit(f"Planet {planet.coords}", planet.get_absolute_url(), planet.planet_type, "planet"))
    if 0 < galaxy < 100 and system > 0:
        hits.append(Hit(f"System {galaxy}:{system}", reverse("system_detail", args=[galaxy, system]), "", "radar"))
    return hits


def _players(text: str) -> list[Hit]:
    rows = Player.objects.filter(_contains("name", text)).select_related("alliance")[:50]
    return [
        Hit(row.name, row.get_absolute_url(), f"[{row.alliance.tag}]" if row.alliance else "", "user")
        for row in _best(rows, text)
    ]


def _alliances(text: str) -> list[Hit]:
    rows = Alliance.objects.filter(_contains("tag", text) | _contains("name", text))[:50]
    found = _best(rows, text, lambda row: row.tag)
    return [Hit(f"[{row.tag}] {row.name}", row.get_absolute_url(), "", "people") for row in found]


def _planets(text: str) -> list[Hit]:
    rows = Occupation.objects.filter(_contains("planet_name", text)).select_related("planet", "owner")[:50]
    return [
        Hit(row.planet_name, row.planet.get_absolute_url(), f"{row.planet.coords} · {row.owner or 'frei'}", "planet")
        for row in _best(rows, text, lambda row: row.planet_name)
    ]


def _tech(text: str) -> list[Hit]:
    rows = TechItem.objects.filter(_contains("name", text), is_placeholder=False)[:80]
    return [
        Hit(row.name, row.get_absolute_url(), row.get_kind_display(), kind_symbol(row.kind))
        for row in _best(rows, text)
    ]


def _plans(user, text: str) -> list[Hit]:
    if not user.can_submit:
        return []
    goals = _best(TeamGoal.objects.open().filter(_contains("title", text)), text, lambda goal: goal.title)
    plans = _best(BuildPlan.objects.filter(_contains("name", text), user=user), text)
    return [Hit(goal.title, goal.get_absolute_url(), "Teamziel", "target") for goal in goals] + [
        Hit(plan.name, plan.get_absolute_url(), "dein Plan", "flag") for plan in plans
    ]


def search(user, menu: Menu, text: str) -> list[Group]:
    """Groups with at least one hit; none for an empty text."""
    text = " ".join(text.split())[:100]
    if not text:
        return []
    groups = [Group("Koordinaten", _coordinates(text)), Group("Seiten", _pages(menu, text))]
    if len(text) > 1:
        groups += [
            Group("Pläne und Teamziele", _plans(user, text)),
            Group("Spieler", _players(text)),
            Group("Techtree", _tech(text)),
            Group("Planeten", _planets(text)),
            Group("Allianzen", _alliances(text)),
        ]
    return [group for group in groups if group.hits]

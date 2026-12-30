"""The menu: every page of iudb, grouped into areas, with who may open it.

This is the only place that knows the menu. The top bar, the tabs of an area, the menu on phones and
the search all read it, so a new page is added here once and looks the same everywhere.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property, lru_cache

from django.urls import reverse
from django.utils import timezone

from fleet.models import FRIENDLY, ForeignFleet
from logistics.models import Offer, Order


@dataclass(frozen=True)
class Page:
    name: str  # URL name
    label: str
    hint: str  # what the page is good for: in the menu and in the search
    right: str = ""  # property of the user that opens the page, "" for everybody who is logged in
    words: str = ""  # further words to find it by


@dataclass(frozen=True)
class Area:
    key: str
    label: str
    icon: str
    pages: tuple[Page, ...]


AREAS = (
    Area(
        "scans",
        "Sondierungen",
        "radar",
        (
            Page("scan_list", "Geoscans", "Gescannte Planeten filtern, bewerten und vergleichen", words="sondierung"),
            Page("scan_unscanned", "Noch nicht gescannt", "Lücken finden und zum Scannen übernehmen"),
            Page("system_refresh", "Systeme auffrischen", "Systeme in deiner Sichtweite mit altem Stand"),
            Page("scan_highscore", "Highscore", "Wer hat wie viel gescannt?"),
        ),
    ),
    Area(
        "universe",
        "Universum",
        "planet",
        (
            Page("universe_overview", "Karte", "Galaxien und Systeme auf einen Blick", words="übersicht universum"),
            Page("player_list", "Spieler", "Punkte, Planeten und Aktivität"),
            Page("alliance_list", "Allianzen", "Punkte, Mitglieder und Diplomatie"),
            Page("reservation_list", "Reservierungen", "Wer will welchen Planeten besiedeln?"),
            Page("universe_statistics", "Statistik", "Planetentypen und Stand der Erkundung"),
        ),
    ),
    Area(
        "tech",
        "Techtree",
        "tree",
        (
            Page("tech_list", "Liste", "Forschungen, Gebäude und Schiffe mit ihren Kosten", words="forschung gebäude"),
            Page("tech_graph", "Karte", "Alle Abhängigkeiten als Bild", words="graph techtree"),
            Page("tech_changes", "Änderungen", "Was sich im Spiel geändert hat"),
            Page("governments", "Staatsformen", "Boni und Mali im Vergleich", words="regierung"),
        ),
    ),
    Area(
        "planning",
        "Planung",
        "flag",
        (
            Page(
                "plan_list",
                "Meine Planung",
                "Deine Pläne: was jetzt dran ist und wann du fertig bist",
                "can_submit",
                words="ausbauplan ausbaupläne ziele",
            ),
            Page("team_goals", "Teamziele", "Was die Allianz gemeinsam erreichen will", "can_submit"),
            Page("planner", "Pfadplaner", "Weg und Kosten zu einem einzelnen Ziel"),
            Page("member_plans", "Mitgliederpläne", "Wer plant was, und wer hängt fest?", "can_manage_members"),
            Page("team_need", "Bedarf", "Was allen für die Teamziele fehlt", "can_manage_members"),
        ),
    ),
    Area(
        "fleet",
        "Flotte",
        "rocket",
        (
            Page("member_ships", "Schiffe", "Wer hat welche Schiffe und wo?", "can_see_economy", words="flotten"),
            Page("incoming_fleets", "Anflüge", "Fremde Flotten auf dem Weg zu uns", "can_see_economy"),
            Page("attack_list", "Abwehr", "Einen Angriff gemeinsam abwehren", "can_see_economy", words="verteidigung"),
            Page("strike_list", "Angriffspläne", "Gemeinsam angreifen, in Wellen", "can_submit"),
            Page("who_can_reach", "Flugzeiten", "Wer kann bis wann dort sein?", "can_see_economy", words="flugzeit"),
        ),
    ),
    Area(
        "economy",
        "Wirtschaft",
        "box",
        (
            Page("order_list", "Bestellungen", "Rohstoffe und Schiffe, die jemand braucht"),
            Page("offer_list", "Angebote", "Was andere übrig haben"),
            Page("incoming_list", "Unterwegs", "Lieferungen, die gerade fliegen", "can_see_economy", words="lieferung"),
            Page("transport_calculator", "Transportrechner", "Wie viele Transporter brauchst du?"),
            Page(
                "economy_overview",
                "Produktion & Rohstoffe",
                "Vorräte und Produktion aller Mitglieder",
                "can_see_economy",
                words="lager wirtschaft",
            ),
            Page("transfer_list", "Transfers", "Wer hat wem wie viel geschickt?", "can_see_economy", words="ranking"),
            Page("treasury", "Allianzkasse", "Credits und Steuern der Allianz", "can_see_economy", words="steuer"),
        ),
    ),
    Area(
        "members",
        "Mitglieder",
        "people",
        (
            Page("member_list", "Übersicht", "Ränge, Spielstile und Heimatplaneten", words="mitglieder"),
            Page("absence_list", "Abwesenheiten", "Wer ist wann nicht da?", "can_submit", words="urlaub"),
            Page("member_planets", "Planeten", "Alle Planeten der Mitglieder"),
            Page("member_buildings", "Gebäude", "Wer hat welche Gebäude?"),
            Page("member_constructions", "Bauschleifen", "Wer baut was, und wo ist Platz?", "can_see_economy"),
            Page("invite_list", "Einladungen", "Neue Mitglieder einladen", "can_manage_members"),
        ),
    ),
)

# Not in the main menu: behind the button "Einfügen" and behind the member's name. They still get tabs.
PASTE = Area(
    "paste",
    "Einfügen",
    "plus",
    (
        Page("paste_new", "Bericht einfügen", "Eine kopierte Spielseite auswerten", "can_submit"),
        Page("paste_list", "Eingefügte Texte", "Was zuletzt kam und was daraus wurde", words="verlauf"),
    ),
)
ACCOUNT = Area(
    "account",
    "Konto",
    "user",
    (
        Page("profile", "Profil", "Heimatplanet, Spielstil, Zugangsschlüssel und Userscript", words="passwort script"),
        Page("site_settings", "Einstellungen", "Allianz, Bewertung und Rechte", "is_alliance_admin"),
        Page("ship_values", "Schiffe im Ranking", "Was ein Schiff in den Transfers zählt", "is_alliance_admin"),
        Page("audit_log", "Protokoll", "Anmeldungen, Einladungen und Änderungen", "is_alliance_admin"),
    ),
)
ALL_AREAS = (*AREAS, PASTE, ACCOUNT)


@lru_cache(maxsize=1)
def _paths() -> list[tuple[str, str, str]]:
    """(path, area key, URL name) of every page, longest path first."""
    paths = [(reverse(page.name), area.key, page.name) for area in ALL_AREAS for page in area.pages]
    return sorted(paths, key=lambda entry: -len(entry[0]))


def locate(path: str) -> tuple[str, str]:
    """(area key, URL name) of the page a path belongs to, ("", "") for none. A detail page belongs to
    the page with the longest path in front of it: "/flotte/abwehr/3/" to "/flotte/abwehr/"."""
    return next(((area, name) for prefix, area, name in _paths() if path.startswith(prefix)), ("", ""))


def nav_section(path: str) -> str:
    """The area a path belongs to, "" for the start page."""
    return locate(path)[0]


def open_counts(user) -> dict[str, int]:
    """What waits for somebody, by URL name: shown as a number in the menu."""
    counts = {
        "order_list": Order.objects.filter(status=Order.Status.OPEN).count(),
        "offer_list": Offer.objects.filter(status=Offer.Status.OPEN).count(),
    }
    if user.can_see_economy:
        fleets = ForeignFleet.objects.filter(incoming=True, recalled=False, arrival_at__gt=timezone.now())
        fleets = fleets.filter(watch__user__is_active=True).exclude(diplomacy__in=FRIENDLY)
        counts["incoming_fleets"] = fleets.count()
    return counts


ALARMS = {"incoming_fleets"}  # counts that are a warning


@dataclass
class MenuPage:
    page: Page
    url: str
    current: bool = False
    count: int = 0

    @property
    def alarm(self) -> bool:
        return self.count > 0 and self.page.name in ALARMS


@dataclass
class MenuArea:
    area: Area
    pages: list[MenuPage] = field(default_factory=list)
    current: bool = False

    @property
    def url(self) -> str:
        return self.pages[0].url

    @property
    def alarm(self) -> int:
        """How many warnings are inside; shown on the area itself."""
        return sum(entry.count for entry in self.pages if entry.alarm)


class Menu:
    """The menu of one member on one page. Built only when a template asks for it."""

    def __init__(self, user, path: str):
        self.user = user
        self.key, self.name = locate(path)

    @cached_property
    def _counts(self) -> dict[str, int]:
        return open_counts(self.user)

    def _area(self, area: Area) -> MenuArea:
        pages = [
            MenuPage(page, reverse(page.name), page.name == self.name, self._counts.get(page.name, 0))
            for page in area.pages
            if not page.right or getattr(self.user, page.right)
        ]
        return MenuArea(area, pages, area.key == self.key)

    @cached_property
    def areas(self) -> list[MenuArea]:
        """The areas with at least one page the member may open."""
        return [area for area in map(self._area, AREAS) if area.pages]

    @cached_property
    def account(self) -> MenuArea:
        return self._area(ACCOUNT)

    @cached_property
    def tabs(self) -> MenuArea | None:
        """The area of the current page, for the tabs; None where there is nothing to switch to."""
        found = next((entry for entry in (*self.areas, self.account) if entry.current), None)
        if found is None and self.key == PASTE.key:
            found = self._area(PASTE)
        return found if found is not None and len(found.pages) > 1 else None

    @property
    def everything(self) -> list[MenuArea]:
        """All areas, for the search."""
        return [entry for entry in (*self.areas, self._area(PASTE), self.account) if entry.pages]

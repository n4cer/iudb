"""What concerns the member on the map: own planets, threats to the alliance, targets of attack plans."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from django.db.models import Prefetch
from django.urls import reverse

from fleet.incoming import incoming
from fleet.models import Attack, Strike, Wave

from .visibility import sights

HOME, THREAT, DRILL, TARGET = "home", "threat", "drill", "target"
ICONS = {HOME: "home", THREAT: "warning", DRILL: "shield", TARGET: "crosshair"}


@dataclass
class Sign:
    kind: str
    coords: tuple[int, int, int | None]
    text: str
    url: str
    when: datetime | None = None

    @property
    def icon(self) -> str:
        return ICONS[self.kind]

    @property
    def place(self) -> str:
        return ":".join(str(part) for part in self.coords if part is not None)

    @property
    def system(self) -> tuple[int, int]:
        return self.coords[:2]


def signs_for(user, now: datetime) -> list[Sign]:
    """Urgent ones first. Everybody gets only what they may see on the pages it comes from."""
    found = []
    if user.can_see_economy:
        for fleet in incoming(now):
            if fleet.suspicious:
                watch = fleet.watch
                coords = (watch.galaxy, watch.system, watch.position)
                text = f"Fremde Flotte im Anflug auf {watch.user.username}"
                found.append(Sign(THREAT, coords, text, reverse("incoming_fleets"), fleet.arrival_at))
        for attack in Attack.objects.open():
            kind, text = (DRILL, "Übung: gedachter Angriff") if attack.is_drill else (THREAT, "Angriff erwartet")
            found.append(Sign(kind, attack.target, text, attack.get_absolute_url(), attack.arrival_at))
    if user.can_submit:
        coming = Prefetch("waves", Wave.objects.filter(arrival_at__gt=now).order_by("arrival_at"), to_attr="coming")
        for strike in Strike.objects.open().prefetch_related(coming):
            text = f"{'Übung: g' if strike.is_drill else 'G'}emeinsamer Angriff"
            when = strike.coming[0].arrival_at if strike.coming else None
            found.append(Sign(TARGET, strike.target, text, strike.get_absolute_url(), when))
    never = datetime.max.replace(tzinfo=now.tzinfo)
    found.sort(key=lambda sign: (sign.kind != THREAT, sign.when or never))
    for sight in sights(user):
        coords = (sight.galaxy, sight.system, sight.position)
        url = reverse("planet_detail", args=coords) if sight.position else reverse("system_detail", args=coords[:2])
        found.append(Sign(HOME, coords, "Dein Planet", url))
    return found

"""Single players marked as enemy or friend, and the player list by diplomacy."""

import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import AuditEvent, User
from core.models import SiteSettings
from fleet.models import Attack, ForeignFleet, PlanetWatch, Strike, Wave
from ingest.models import Paste
from mcp.tools import TOOLS, Context
from scans.models import GeoScan, Planet
from techtree.models import MemberPlanet
from universe.handlers import _merge_player
from universe.models import Alliance, Occupation, Player, Reservation

pytestmark = pytest.mark.django_db


@pytest.fixture
def raider():
    player = Player.objects.create(name="SpielerA")
    planet = Planet.objects.create(galaxy=3, system=42, position=2)
    Occupation.objects.create(planet=planet, owner=player, seen_at=timezone.now())
    return player


def mark(client, player, value="enemy", note="raubt Transporte"):
    return client.post(reverse("player_mark", args=[player.pk]), {"mark": value, "mark_note": note}, follow=True)


def test_mark_shows_everywhere(admin_client, admin_user, raider):
    ally = Alliance.objects.create(tag="AllyB")
    Player.objects.filter(pk=raider.pk).update(alliance=ally)
    body = mark(admin_client, raider).content.decode()
    assert "Markiert als <strong>Feind</strong>: raubt Transporte" in body and "von chef am" in body
    for url in (
        reverse("player_list"),
        reverse("system_detail", args=[3, 42]),
        ally.get_absolute_url(),
    ):
        assert (
            '<span class="badge mark-enemy" title="raubt Transporte">Feind</span>'
            in admin_client.get(url).content.decode()
        )
    event = AuditEvent.objects.get(action="player.marked")
    assert event.message == "Markierung SpielerA → Feind" and event.data == {"note": "raubt Transporte"}
    ctx = Context(user=admin_user, site=SiteSettings.load(), base_url=lambda path: path)
    assert TOOLS["find_player"].run(ctx, {"name": "SpielerA"})["players"][0]["mark"] == "Feind"
    positions = TOOLS["solar_system"].run(ctx, {"galaxy": 3, "system": 42})["positions"]
    assert positions[1]["mark"] == "Feind"


def test_marks_show_on_the_map(member_client, raider):
    def body(**params):
        return member_client.get(reverse("universe_overview"), params).content.decode()

    assert 'class="sys pol-neutral"' in body(ansicht="politik") and "Feind: " not in body()
    Player.objects.filter(pk=raider.pk).update(mark="enemy")
    friend = Player.objects.create(name="SpielerB", mark="friend")
    for position, system in ((3, 42), (1, 43)):
        planet = Planet.objects.create(galaxy=3, system=system, position=position)
        Occupation.objects.create(planet=planet, owner=friend, seen_at=timezone.now())
    page = body()  # dots and names in every colouring
    assert "3:42 · 2 besiedelt · Feind: SpielerA · Freund: SpielerB" in page
    assert '<i class="dot is-enemy"></i><i class="dot is-friend"></i></span>' in page
    page = body(ansicht="politik")
    assert 'class="sys pol-enemy"' in page and 'class="sys pol-friend"' in page
    ally = Alliance.objects.create(tag="AllyB", status="war")
    Player.objects.filter(pk=raider.pk).update(alliance=ally)
    assert 'class="sys pol-war"' in body(ansicht="politik")  # the war comes first


def test_short_info_of_a_system(member_client, raider):
    Player.objects.filter(pk=raider.pk).update(mark="enemy", alliance=Alliance.objects.create(tag="AllyB"))
    Planet.objects.create(galaxy=3, system=42, position=4, planet_type="Nichts")
    url = reverse("system_detail", args=[3, 42])
    body = member_client.get(url, {"kurz": 1}, headers={"HX-Request": "true"}).content.decode()
    assert "<html" not in body and 'id="peek-title">System 3:42<' in body
    assert "SpielerA" in body and "[AllyB]" in body and ">Feind</span>" in body
    assert "Für kein Mitglied in Sichtweite" in body and f'href="{url}">Zur Systemseite' in body
    assert body.count("<li>") == 1  # an empty position is left out
    assert "<html" in member_client.get(url, {"kurz": 1}).content.decode()  # opened as an address
    empty = member_client.get(reverse("system_detail", args=[3, 77]), {"kurz": 1}, headers={"HX-Request": "true"})
    assert "noch keine Planetendaten" in empty.content.decode()
    assert '<dialog id="system-peek"' in member_client.get(reverse("universe_overview")).content.decode()


def test_map_filters(member_client, member, raider):
    def page(**params):
        return member_client.get(reverse("universe_overview"), params)

    def hits(**params):
        return page(**params).context["first_hits"]

    now = timezone.now()
    Player.objects.filter(pk=raider.pk).update(alliance=Alliance.objects.create(tag="A&B"))
    paste = Paste.objects.create(raw_text="Sondierungen", submitted_by=member)
    for system, life in ((42, 200), (43, 200), (44, 10)):  # free planets, the last one is weak
        planet = Planet.objects.create(galaxy=3, system=system, position=5)
        planet.latest_geoscan = GeoScan.objects.create(
            planet=planet, paste=paste, planet_type="Gesteinsplanet", reported_at=now, life_conditions=life, gravity=1,
            iron_density=life, chem_density=life, ice_density=life,
        )  # fmt: skip
        planet.save()
    assert "searching" not in page().content.decode() and page().context["searching"] is False
    assert hits(q="spielera") == hits(alliance="A&B") == [(3, 42)]
    assert hits(free="medium") == [(3, 42), (3, 43)]
    assert hits(free="medium", q="SpielerA") == [(3, 42)]  # everything has to fit
    Reservation.objects.create(planet=Planet.objects.get(system=43), user=member, expires_at=now + timedelta(days=3))
    assert hits(free="medium") == [(3, 42)]
    body = page(alliance="A&B", ansicht="politik").content.decode()
    assert 'class="sys hit pol-neutral"' in body and "<strong>1 System</strong> gefunden" in body
    assert 'href="?ansicht=alter&amp;alliance=A%26B"' in body  # another colouring keeps the filter
    assert "Kein System passt" in page(q="niemand").content.decode()
    assert page(alliance="gibt es nicht").status_code == 200


def test_what_concerns_the_member_is_on_the_map(client, member, guest):
    now, soon = timezone.now(), timezone.now() + timedelta(hours=2)
    MemberPlanet.objects.create(user=member, game_id=1, galaxy=3, system=40, position=3)
    watch = PlanetWatch.objects.create(user=member, observed_at=now, galaxy=3, system=40, position=3)
    ForeignFleet.objects.create(watch=watch, arrival_at=soon, diplomacy="war")
    ForeignFleet.objects.create(watch=watch, arrival_at=soon, diplomacy="ally")  # no threat
    Attack.objects.create(galaxy=3, system=41, position=1, arrival_at=soon, is_drill=True)
    Attack.objects.create(galaxy=3, system=41, position=2, arrival_at=now - timedelta(hours=1))  # over
    plan = Strike.objects.create(galaxy=3, system=43, position=5)
    for hours in (-1, 5, 3):
        Wave.objects.create(strike=plan, name="Welle", arrival_at=now + timedelta(hours=hours))

    def signs(user):
        client.force_login(user)
        response = client.get(reverse("universe_overview"))
        assert response.status_code == 200
        return [(sign.kind, sign.place) for sign in response.context["signs"]], response

    found, response = signs(member)
    assert found == [("threat", "3:40:3"), ("drill", "3:41:1"), ("target", "3:43:5"), ("home", "3:40:3")]
    assert response.context["signs"][2].when == now + timedelta(hours=3)  # the next wave
    assert "Fremde Flotte im Anflug auf mitglied" in response.content.decode()
    body = client.get(reverse("system_detail", args=[3, 43])).content.decode()
    assert f'href="{plan.get_absolute_url()}">Gemeinsamer Angriff</a>' in body
    assert signs(guest)[0] == []
    body = client.get(reverse("system_detail", args=[3, 43])).content.decode()
    assert "Gemeinsamer Angriff" not in body


def test_removing_a_mark_drops_the_note(admin_client, raider):
    mark(admin_client, raider)
    mark(admin_client, raider)  # unchanged: not logged again
    assert AuditEvent.objects.filter(action="player.marked").count() == 1
    body = mark(admin_client, raider, "").content.decode()
    raider.refresh_from_db()
    assert (raider.mark, raider.mark_note) == ("", "") and "Markiert als" not in body


def test_only_leaders_mark(client, make_user, member, raider):
    client.force_login(member)
    assert mark(client, raider).status_code == 403
    assert "Als Feind oder Freund" not in client.get(raider.get_absolute_url()).content.decode()
    leader = make_user("hc")
    User.objects.filter(pk=leader.pk).update(game_rank="hc")
    client.force_login(leader)
    assert mark(client, raider, "friend", "").status_code == 200
    assert mark(client, raider, "unsinn").status_code == 200  # refused with a message
    raider.refresh_from_db()
    assert raider.mark == "friend" and raider.marked_by == leader


def test_groups_match_the_filtered_list(member_client):
    SiteSettings.objects.update_or_create(pk=1, defaults={"alliance_tag": "Wir"})
    # the own alliance counts as own, whatever its stored status
    for tag, status in (("WIR", "ally"), ("AllyB", "ally"), ("AllyC", "war"), ("AllyD", "nap"), ("AllyE", "")):
        ally = Alliance.objects.create(tag=tag, status=status)
        Player.objects.create(name=f"von {tag}", alliance=ally)
    Player.objects.create(name="allein", mark="enemy")
    Player.objects.create(name="befreundet", mark="friend")
    body = member_client.get(reverse("player_list")).content.decode()
    groups = re.findall(r'class="chip" href="\?(\w+=\w+)".*?<small class="muted">(\d+)</small>', body)
    assert dict(groups) == {
        "mark=enemy": "1",
        "mark=friend": "1",
        "status=war": "1",
        "status=nap": "1",
        "status=ally": "1",
        "status=own": "1",
        "status=neutral": "1",
        "status=none": "2",
    }
    for query, count in groups:
        assert f"{count} Spieler ·" in member_client.get(f"{reverse('player_list')}?{query}").content.decode()
    assert "2 Spieler ·" in member_client.get(reverse("player_list") + "?mark=any").content.decode()


def test_mark_survives_a_rename(raider, member):
    """The newer mark wins when two rows turn out to be the same player."""
    now = timezone.now()
    known = Player.objects.create(name="SpielerB", game_id=7, mark="friend", marked_at=now - timedelta(days=2))
    Player.objects.filter(pk=raider.pk).update(mark="enemy", mark_note="neu", marked_by=member, marked_at=now)
    _merge_player(known, Player.objects.get(pk=raider.pk))
    assert (known.mark, known.mark_note, known.marked_by) == ("enemy", "neu", member)

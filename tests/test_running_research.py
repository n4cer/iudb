"""The running research: read from the game's pages, and what the planning makes of it."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from ingest.models import Paste
from ingest.parsers.api_json import ApiResearchParser
from ingest.parsers.planet_status import PlanetStatusParser, research_record
from ingest.services import process, submit
from planning.holdings import member_state
from planning.models import BuildPlan
from planning.timeline import timeline
from techtree.models import MemberResearch, OwnedTech, TechItem

from .helpers import fixture_text
from .test_build_plan import HOME, goal, make_item, make_planet
from .test_forecast import forecast_of, outlook_of, runs, stock

API = "api_research_2026-12-10.json"
START = "start_page_phone_2026-12-20.txt"
OVERVIEW = "research_overview_2026-12-09.txt"
SETTLING = "exterrestrisches Siedeln"

pytestmark = pytest.mark.django_db


def response(**changes) -> str:
    return json.dumps({**json.loads(fixture_text(API)), **changes})


def send(text, user, when):
    """Store and process a page as if it had been sent at ``when``."""
    paste = Paste.objects.create(raw_text=text, submitted_by=user)
    Paste.objects.filter(pk=paste.pk).update(submitted_at=when)
    return process(Paste.objects.get(pk=paste.pk))


def research(user, item, hours=None, **fields):
    now = timezone.now()
    ends = now + timedelta(hours=hours) if hours is not None else None
    fields = {"observed_at": now, "completes_at": ends, **fields}
    return MemberResearch.objects.create(user=user, item=item, name=item.name, **fields)


@pytest.fixture
def plan(member):
    return BuildPlan.objects.create(user=member, name="Werft", is_active=True)


@pytest.fixture
def robotics():
    return make_item("Robotik", "research", fp=100)


# --- reading ----------------------------------------------------------------------------------------


def test_the_research_response_names_the_running_research():
    record = ApiResearchParser().parse(fixture_text(API)).records[-1]
    assert record.kind == "research_status"
    assert record.data == {
        "name": SETTLING,
        "game_id": "exterrestrisches_siedeln",
        "started_at": datetime(2026, 12, 9, 18, 2, 48, tzinfo=UTC),
        "points": pytest.approx(6093.09, abs=0.01),
        "points_needed": 25000,
        "fp_per_hour": pytest.approx(487.31, abs=0.01),
        "completes_at": datetime(2026, 12, 11, 21, 20, 54, tzinfo=UTC),
    }


def test_other_forms_of_the_response():
    def status(text):
        return [r.data for r in ApiResearchParser().parse(text).records if r.kind == "research_status"]

    assert status(response(activeResearch=None)) == [{"name": ""}]
    assert status(response(activeResearch="?")) == status(response(activeResearch={"research_id": 7})) == []
    without = json.loads(fixture_text(API))
    del without["activeResearch"]
    assert status(json.dumps(without)) == []
    (bare,) = status(response(researchProgress=None))
    assert bare["name"] == SETTLING and bare["points"] and bare["completes_at"] is None


@pytest.mark.parametrize(
    ("page", "name", "points", "rate"),
    [
        (START, "semiintelligente KI Technik", (51838.5, 70000), 659.93),
        ("start_page_colony_2026-12-21.txt", "verbesserte Bautechnik", (13931.5, 35000), 1178.91),
    ],
)
def test_the_start_page_shows_it_too(page, name, points, rate):
    data = PlanetStatusParser().parse(fixture_text(page)).records[0].data
    assert (data["name"], (data["points"], data["points_needed"]), data["fp_per_hour"]) == (name, points, rate)
    assert timezone.localtime(data["completes_at"]).strftime("%d.%m. %H") in ("22.12. 01", "22.12. 06")


def test_the_sidebar_of_any_page_shows_it():
    record = research_record(fixture_text("alliance_treasury_2026-12-14.txt"))
    assert record.data["name"] and record.data["points"] < record.data["points_needed"] and record.data["fp_per_hour"]
    phone = "PLANETENSTATUS\n🔬 Forschungspunkte\n659,93 FP/h\n🧪 Robotik\n45 / 100 FP\nLAGER"
    assert research_record(phone).data == {
        "name": "Robotik",
        "points": 45,
        "points_needed": 100,
        "fp_per_hour": 659.93,
        "from_page": True,
    }
    assert research_record(phone.replace("\n🧪 Robotik\n45 / 100 FP", "")).data == {"name": "", "from_page": True}
    assert research_record(phone.replace("45 / 100 FP", "bald")) is None
    assert research_record(phone.replace("\nLAGER", "")) is None


def test_a_page_without_a_running_research_says_nothing():
    assert research_record("FORSCHUNGSSTATUS\nAktuelle Forschung") is None
    assert research_record("FORSCHUNGSSTATUS\nKeine laufende Forschung.") is None


# --- storing ----------------------------------------------------------------------------------------


def test_the_newest_page_counts(member):
    now = timezone.now()
    old = send(fixture_text(API), member, now - timedelta(hours=2))
    row = MemberResearch.objects.get()
    assert row.item == TechItem.objects.get(name=SETTLING) and row.name == SETTLING
    send(response(activeResearch=None), member, now)
    row = MemberResearch.objects.get()
    assert (row.item, row.name, row.completes_at, row.observed_at) == (None, "", None, now)
    process(old)  # reparse of the older page
    assert MemberResearch.objects.get().item is None


def test_the_overview_keeps_known_times_of_the_same_research(member):
    now, text = timezone.now(), fixture_text(OVERVIEW).replace("PLANETENSTATUS", "")  # without the sidebar
    send(text, member, now - timedelta(hours=3))
    row = MemberResearch.objects.get()
    assert row.name == "Wo finde ich die besten Pornoseiten?" and row.completes_at is None
    ends = now + timedelta(hours=5)
    MemberResearch.objects.update(completes_at=ends)
    newer = send(text, member, now)
    assert MemberResearch.objects.get().completes_at == ends
    # the time is up, but the page still shows it as running: the time was wrong
    MemberResearch.objects.update(completes_at=now - timedelta(hours=1))
    process(newer)
    assert MemberResearch.objects.get().completes_at is None


@pytest.mark.parametrize(("hours", "done"), [(-1, True), (1, False)])
def test_the_start_page_shows_the_next_research_so_the_last_one_is_done(member, robotics, hours, done):
    row = research(member, robotics, hours=hours)
    MemberResearch.objects.update(observed_at=row.observed_at - timedelta(hours=9))
    submit(fixture_text(START), member)
    assert MemberResearch.objects.get().name == "semiintelligente KI Technik"
    assert OwnedTech.objects.filter(user=member, item=robotics).exists() is done


def test_no_research_in_the_sidebar_ends_the_last_one(member, robotics):
    row = research(member, robotics, points=0, fp_per_hour=50)  # 100 points: two hours
    MemberResearch.objects.update(observed_at=row.observed_at - timedelta(hours=3))
    submit("PLANETENSTATUS\n⛓️ Eisen(0/h)\n5\n🔬 Forschungspunkte\n50 FP/h\nLAGER", member)
    assert MemberResearch.objects.get().name == ""
    assert OwnedTech.objects.filter(user=member, item=robotics).exists()


def test_the_research_list_decides_itself_what_is_done(member):
    now = timezone.now()
    send(fixture_text(API), member, now - timedelta(hours=9))
    MemberResearch.objects.update(completes_at=now - timedelta(hours=1))
    send(response(activeResearch=None), member, now)
    assert not OwnedTech.objects.filter(user=member, item__name=SETTLING).exists()


# --- planning ---------------------------------------------------------------------------------------


def test_the_next_research_waits_for_the_running_one(plan, member, robotics):
    alloys = make_item("Legierungen", "research", [robotics], fp=300)
    make_planet(member, {})
    stock(member, rate=50)
    research(member, robotics, hours=2)
    goal(plan, alloys)
    outlook = outlook_of(plan)
    assert runs(outlook.forecast) == [("Legierungen", "Forschung", 2, 8)]  # no step for Robotik
    assert outlook.forecast.runs[0].reason == "nach der laufenden Forschung"
    assert outlook.result.fp == 300 and not outlook.current
    bar = timeline(outlook.forecast).rows[0].bars[0]
    assert (bar.title, bar.css) == ("Robotik", "busy") and bar.detail.startswith("läuft schon")


def test_an_unrelated_research_blocks_the_laboratory_as_well(plan, member, robotics):
    make_planet(member, {})
    stock(member, rate=50)
    research(member, make_item("Astronomie", "research", fp=900), hours=4)
    goal(plan, robotics)
    assert runs(forecast_of(plan)) == [("Robotik", "Forschung", 4, 6)]


def test_a_building_waits_for_the_running_research(plan, member, robotics):
    yard = make_item("Werft", requires=[robotics], duration="1 Std.")
    make_planet(member, {})
    research(member, robotics, hours=2)
    goal(plan, yard, 1, HOME)
    forecast = forecast_of(plan)
    assert runs(forecast) == [("Werft", "Heimat", 2, 3)]
    assert forecast.runs[0].reason == "nach der laufenden Forschung"


def test_the_goal_itself_runs(plan, member, robotics, member_client):
    make_planet(member, {})
    row = research(member, robotics, hours=2)
    goal(plan, robotics)
    outlook = outlook_of(plan)
    (state,) = outlook.result.goals
    assert (state.running, state.missing, state.done, state.steps) == (1, 0, False, [])
    assert abs(outlook.finish - row.completes_at) < timedelta(seconds=1)
    assert "wird gerade erforscht" in member_client.get(plan.get_absolute_url()).content.decode()


def test_after_its_time_it_counts_as_done(plan, member, robotics):
    research(member, robotics, hours=-1)
    goal(plan, robotics)
    outlook = outlook_of(plan)
    assert outlook.result.goals[0].done and outlook.forecast.lanes == []


def test_the_end_is_worked_out_if_the_page_does_not_tell_it(member, robotics):
    now = timezone.now()
    row = research(member, robotics, points=40, observed_at=now - timedelta(hours=1))
    assert row.ends_at() is None
    assert row.ends_at(20) == now + timedelta(hours=2)
    assert member_state(member, now).research == row  # without a rate it just runs


def test_without_an_end_nothing_after_it_has_a_date(plan, member, robotics):
    yard = make_item("Werft", requires=[robotics], duration="1 Std.")
    make_planet(member, {})
    research(member, robotics)
    goal(plan, robotics)
    goal(plan, yard, 1, HOME)
    outlook = outlook_of(plan)
    assert outlook.finish is None and outlook.forecast.runs == [] and timeline(outlook.forecast) is None


def test_a_research_marked_as_done_does_not_run_any_more(plan, member, robotics):
    research(member, robotics, hours=5)
    OwnedTech.objects.create(user=member, item=robotics)
    state = member_state(member, timezone.now())
    assert state.research is None and state.have.researching is None


def test_from_the_page_to_the_plan(member, member_client):
    """The whole way with a real response, moved to today."""
    now = timezone.now()
    data = json.loads(fixture_text(API))
    data["researchProgress"]["estimatedCompletionAt"] = (now + timedelta(hours=6)).isoformat()
    submit(json.dumps(data), member)
    plan = BuildPlan.objects.create(user=member, name="Siedeln", is_active=True)
    goal(plan, TechItem.objects.get(name=SETTLING))
    assert "wird gerade erforscht" in member_client.get(plan.get_absolute_url()).content.decode()
    assert member_client.get(reverse("home")).status_code == 200

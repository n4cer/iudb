"""The schedule of a plan as a picture: a row per lane, bars and marks at percent of the width."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.utils import timezone

from .forecast import BUILD, RESEARCH, SOON, TRANSPORT, Forecast, Run

STEPS = (1, 3, 6, 12, 24, 48, 168, 336, 720, 2160, 8760)  # hours between two marks
MAX_TICKS = 8
CLOSE = 2.5  # percent; marks closer than this become one
WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


@dataclass
class Bar:
    left: float  # percent
    width: float
    css: str  # the kind of the item, "busy" or "wait"
    title: str
    detail: str = ""
    goal: int = 0  # number of the goal it belongs to, 0: none
    url: str = ""


@dataclass
class Row:
    icon: str
    label: str
    bars: list[Bar] = field(default_factory=list)


@dataclass
class Mark:
    """One or more goals reached at about the same time."""

    left: float
    numbers: list[int]
    details: list[str]

    @property
    def label(self) -> str:
        return ", ".join(map(str, self.numbers)) if len(self.numbers) <= 4 else f"{len(self.numbers)} Ziele"

    @property
    def title(self) -> str:
        return "Ziel erreicht" if len(self.numbers) == 1 else f"{len(self.numbers)} Ziele erreicht"


@dataclass
class Timeline:
    rows: list[Row]
    ticks: list[tuple[float, str]]  # (percent, label)
    marks: list[Mark]  # when the goals are reached

    @property
    def has_ships(self) -> bool:
        return any(row.icon == "rocket" for row in self.rows)


def _moment(now: datetime, hours: float) -> str:
    return f"{timezone.localtime(now + timedelta(hours=hours)):%d.%m. %H:%M}"


def _ticks(now: datetime, span: float) -> list[tuple[float, str]]:
    step = next((step for step in STEPS if span / step <= MAX_TICKS), STEPS[-1])
    local = timezone.localtime(now)
    # full hours of the clock, or midnight
    time = local.replace(minute=0, second=0, microsecond=0, hour=local.hour // step * step if step < 24 else 0)
    ticks = []
    while True:
        time += timedelta(hours=step)
        left = 100 * (time - local).total_seconds() / 3600 / span
        if left > 97:
            return ticks
        day = f"{WEEKDAYS[time.weekday()]} {time:%d.%m.}" if step < 168 else f"{time:%d.%m.}"
        ticks.append((left, day if time.hour == 0 else f"{time:%H} Uhr"))


def _stretches(run: Run) -> list[tuple[float, float]]:
    """The run without the breaks between its parts."""
    result: list[list[float]] = []
    for block in run.blocks:
        if result and block.start - result[-1][1] <= SOON:
            result[-1][1] = block.end
        else:
            result.append([block.start, block.end])
    return [(start, end) for start, end in result]


def _marks(forecast: Forecast, span: float) -> list[Mark]:
    reached = [
        (end, number, state.goal.title)
        for number, (state, end) in enumerate(zip(forecast.goals, forecast.ends, strict=True), start=1)
        if not state.done and forecast.finish_of(number - 1)
    ]
    marks: list[Mark] = []
    for end, number, title in sorted(reached):
        left, detail = 100 * end / span, f"{number}. {title}: {_moment(forecast.now, end)}"
        if marks and left - marks[-1].left < CLOSE:
            marks[-1].numbers.append(number)
            marks[-1].details.append(detail)
        else:
            marks.append(Mark(left, [number], [detail]))
    return marks


def timeline(forecast: Forecast | None) -> Timeline | None:
    """None without anything to show."""
    if forecast is None or not forecast.runs:
        return None
    now = forecast.now
    last = max([forecast.end, *(run.end for run in forecast.runs if run.end_at)], default=0)
    span = max(last, 1) * 1.02
    numbers = {id(state): number for number, state in enumerate(forecast.goals, start=1)}
    rows = []
    for lane in forecast.lanes:
        if lane.kind == RESEARCH:
            row = Row("flask", lane.label)
        else:
            row = Row("building" if lane.kind == BUILD else "rocket", lane.label)
        for name, start, end in lane.busy:
            detail = f"läuft schon, bis {_moment(now, end)}"
            row.bars.append(Bar(100 * start / span, 100 * (end - start) / span, "busy", name, detail))
        for run in lane.runs:
            if run.end_at is None:
                continue
            number, first = numbers.get(id(run.state), 0), run.blocks[0]
            if run.waits_for and first.start - first.ready > span / 100:
                width = 100 * (first.start - first.ready) / span
                name = "Transport" if run.waits_for == TRANSPORT else forecast.names.get(run.waits_for, run.waits_for)
                detail = f"bis {_moment(now, first.start)}, für {run.step.title}"
                row.bars.append(Bar(100 * first.ready / span, width, "wait", f"Warten auf {name}", detail, number))
            for start, end in _stretches(run):
                detail = f"{_moment(now, start)} bis {_moment(now, end)}"
                bar = Bar(100 * start / span, 100 * (end - start) / span, f"kind-{run.step.item.kind}", run.step.title)
                bar.detail, bar.goal, bar.url = detail, number, run.step.item.get_absolute_url()
                row.bars.append(bar)
        rows.append(row)
    return Timeline(rows, _ticks(now, span), _marks(forecast, span))

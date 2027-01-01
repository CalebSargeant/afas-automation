"""Calendar leave to AFAS leave requests. Pure: no browser, no database, no clock.

The calendar is the source of truth. A day is leave when it holds an all-day
event whose subject starts with one of ``LEAVE_PREFIXES``. Consecutive working
days become one vacation request, each approved in Slack before it is filed. A
day off on the same weekday week after week is a standing arrangement, not a
holiday, so it becomes one weekly series and never a run of one-day requests.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

#: Lone days on one weekday, a week apart, before they count as a weekly series.
SERIES_MIN = 3
#: Range requests still waiting for a click in Slack or for the filing run.
OPEN = frozenset({"awaiting_approval", "approved"})
#: Range requests that hold their days: filed, being filed, or turned down.
SETTLED = frozenset({"in_flight", "requested", "booked", "rejected", "needs_reconciliation"})
WEEK = timedelta(days=7)


def working(d: date) -> bool:
    return d.weekday() < 5


def next_working(d: date) -> date:
    d += timedelta(days=1)
    while not working(d):
        d += timedelta(days=1)
    return d


def _previous_working(d: date) -> date:
    d -= timedelta(days=1)
    while not working(d):
        d -= timedelta(days=1)
    return d


def days(first: date, last: date) -> list[date]:
    """The working days from ``first`` to ``last``, both included."""
    span = (first + timedelta(days=n) for n in range((last - first).days + 1))
    return [d for d in span if working(d)]


@dataclass(frozen=True)
class Series:
    weekday: int
    first: date
    last: date
    #: The week after ``last`` is past the horizon, so the series may go on.
    open_ended: bool

    def dates(self) -> list[date]:
        return [self.first + WEEK * n for n in range((self.last - self.first).days // 7 + 1)]


@dataclass
class Plan:
    #: New vacation requests to put to Slack, as (first, last) working days.
    ranges: list[tuple[date, date]] = field(default_factory=list)
    #: Open range rows the calendar no longer holds as they are.
    stale: list[int] = field(default_factory=list)
    #: Weekly series no row knows about yet.
    series: list[Series] = field(default_factory=list)
    #: Weekly rows whose end moved, with the series as it is now.
    moved: list[tuple[int, Series]] = field(default_factory=list)


def ranges(candidates: Iterable[date]) -> list[tuple[date, date]]:
    """Consecutive working days as (first, last). A weekend does not break a range."""
    out: list[tuple[date, date]] = []
    for d in sorted(candidates):
        if out and d == next_working(out[-1][1]):
            out[-1] = (out[-1][0], d)
        else:
            out.append((d, d))
    return out


def weekly_series(leave: set[date], end: date) -> list[Series]:
    """Chains of leave a week apart with at least SERIES_MIN lone days in them.

    A lone day has no leave on the working day before or after it, which tells a
    standing day off from the same weekday inside a long holiday. The whole chain
    is the series, the weeks it runs through a holiday included.
    """
    found = []
    for d in sorted(leave):
        if d - WEEK in leave:
            continue
        chain = [d]
        while chain[-1] + WEEK in leave:
            chain.append(chain[-1] + WEEK)
        lone = [
            c for c in chain if _previous_working(c) not in leave and next_working(c) not in leave
        ]
        if len(lone) >= SERIES_MIN:
            found.append(Series(d.weekday(), d, chain[-1], chain[-1] + WEEK > end))
    return found


def plan(
    leave: Iterable[date],
    booked: set[date],
    rows: list[dict],
    start: date,
    end: date,
) -> Plan:
    """What to ask for, given the calendar's leave, AFAS's and the ledger's rows.

    ``leave`` is read from ``start`` to ``end``. Days AFAS holds as leave, days of a
    range that is filed or turned down, and days of a known weekly series are never
    asked for again. A range that reaches ``end`` waits, as it may go on past it.
    """
    leave = {d for d in leave if start <= d <= end and working(d)}
    found = weekly_series(leave, end)
    in_series = {d for s in found for d in s.dates()}

    weekly = [r for r in rows if r["kind"] == "weekly"]
    taken = set(booked)
    for r in rows:
        if r["kind"] == "range" and r["state"] in SETTLED:
            taken.update(days(r["first_day"], r["last_day"]))
    for r in weekly:
        taken.update(
            d for d in leave if d.weekday() == r["weekday"] and r["first_day"] <= d <= r["last_day"]
        )

    out = Plan()
    for first, last in ranges(leave - in_series - taken):
        if next_working(last) <= end:
            out.ranges.append((first, last))

    # What the calendar still shows of a request, once its first days have passed.
    today_on = start if working(start) else next_working(start)
    for r in rows:
        if r["kind"] == "range" and r["state"] in OPEN:
            seen = (max(r["first_day"], today_on), r["last_day"])
            if seen in out.ranges:
                out.ranges.remove(seen)
            else:
                out.stale.append(r["id"])

    matched: set[int] = set()
    for s in found:
        row = next(
            (
                r
                for r in weekly
                if r["id"] not in matched
                and r["weekday"] == s.weekday
                and r["first_day"] <= s.last
                and s.first <= r["last_day"] + WEEK
            ),
            None,
        )
        if row is None:
            out.series.append(s)
            continue
        matched.add(row["id"])
        if (row["last_day"], row["open_ended"]) != (s.last, s.open_ended):
            out.moved.append((row["id"], s))
    return out

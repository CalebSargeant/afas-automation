"""Work calendar holds: family appointments shown as Busy in the work calendar.

The rules, with no I/O. Reading the family calendar is :mod:`family_calendar`,
writing Outlook is :mod:`owa_holds`, and :func:`reconcile` takes both as
arguments, so every decision here is tested without a network or a browser.

A hold carries a generic subject and nothing else. The work calendar is a
corporate one and this repository is public, so no summary, place or note of a
family event ever leaves this module.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo


@dataclass(frozen=True, order=True)
class Hold:
    start: datetime
    end: datetime
    subject: str


@dataclass(frozen=True)
class Rules:
    tz: ZoneInfo
    work_start: time = time(8, 30)
    work_end: time = time(17, 30)
    #: Weekday numbers, Monday 0. On these days the afternoon after
    #: ``office_stop`` is held too, for the trip home.
    office_days: frozenset[int] = frozenset()
    office_stop: time = time(16, 30)
    subject: str = "Busy"


class HoldsError(RuntimeError):
    """Outlook did not end up as intended."""


class Unconfirmed(HoldsError):
    """A hold was saved and never showed up. Nothing more is made until it does."""

    def __init__(self, hold: Hold, tz: ZoneInfo):
        super().__init__(f"the hold saved for {when(hold, tz)} never showed up in Outlook")
        self.hold = hold


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def when(hold: Hold, tz: ZoneInfo) -> str:
    start, end = hold.start.astimezone(tz), hold.end.astimezone(tz)
    return f"{start:%a %d-%m %H:%M}-{end:%H:%M}"


def _local(value: datetime, tz: ZoneInfo) -> datetime:
    """A floating time is read as local, the way a calendar app shows it."""
    return value.astimezone(tz) if value.tzinfo else value.replace(tzinfo=tz)


def busy_spans(events: Iterable, tz: ZoneInfo) -> list[tuple[datetime, datetime]]:
    """The family events that make someone busy, as ``(start, end)`` in ``tz``.

    ``events`` are icalendar VEVENTs. An all-day event has a date, not a time,
    and blocks nothing; nor does one marked free (TRANSP transparent) or a
    cancelled one.
    """
    spans = []
    for event in events:
        start = event.get("DTSTART")
        if start is None or not isinstance(start.dt, datetime):
            continue
        if str(event.get("TRANSP", "")).lower() == "transparent":
            continue
        if str(event.get("STATUS", "")).lower() == "cancelled":
            continue
        begin = _local(start.dt, tz)
        if event.get("DTEND") is not None:
            end = event["DTEND"].dt
        elif event.get("DURATION") is not None:
            end = begin + event["DURATION"].dt
        else:
            end = begin
        if isinstance(end, datetime) and _local(end, tz) > begin:
            spans.append((begin, _local(end, tz)))
    return spans


def _merge(spans: Iterable[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(s for s in spans if s[1] > s[0]):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def plan(
    busy: Iterable[tuple[datetime, datetime]], first_day: date, days: int, rules: Rules
) -> list[Hold]:
    """The holds the work calendar should carry, weekdays only, clipped to work hours.

    Holds that overlap or touch become one, so a run of appointments is one block.
    """
    busy = list(busy)
    holds = []
    for n in range(days):
        day = first_day + timedelta(days=n)
        if day.weekday() >= 5:
            continue
        opens = datetime.combine(day, rules.work_start, rules.tz)
        closes = datetime.combine(day, rules.work_end, rules.tz)
        spans = [(max(start, opens), min(end, closes)) for start, end in busy]
        if day.weekday() in rules.office_days:
            stop = datetime.combine(day, rules.office_stop, rules.tz)
            spans.append((max(stop, opens), closes))
        holds.extend(Hold(start, end, rules.subject) for start, end in _merge(spans))
    return holds


def diff(desired: Iterable[Hold], recorded: Iterable[Hold]) -> tuple[list[Hold], list[Hold]]:
    """What to make and what to remove. Only holds the bot recorded can be removed."""
    want, have = set(desired), set(recorded)
    return sorted(want - have), sorted(have - want)


def describe(make: list[Hold], remove: list[Hold], tz: ZoneInfo, *, done: bool = False) -> str:
    verbs = ("made", "removed") if done else ("make", "remove")
    return "; ".join(
        f"{verb} {len(group)}: " + ", ".join(when(h, tz) for h in group)
        for verb, group in zip(verbs, (make, remove), strict=True)
        if group
    )


def digest(make: list[Hold], remove: list[Hold]) -> str:
    """Names a plan, so a dry run says each one once."""
    keys = [
        f"{sign}{h.subject}/{h.start.timestamp():.0f}/{h.end.timestamp():.0f}"
        for sign, group in (("+", make), ("-", remove))
        for h in sorted(group)
    ]
    return hashlib.sha256("|".join(keys).encode()).hexdigest()[:16]


class Outlook(Protocol):
    def seen(self, week: date) -> set[Hold] | None:
        """The holds that week shows, or None when it shows no event at all."""

    def create(self, hold: Hold) -> None:
        """Make it, and raise unless the week view then shows it."""

    def delete(self, hold: Hold) -> None:
        """Remove it, and raise if the week view still shows it."""


class Ledger(Protocol):
    def remember(self, hold: Hold, by_hand: bool = False) -> None: ...
    def confirm(self, hold: Hold) -> None: ...
    def forget(self, hold: Hold) -> None: ...


@dataclass
class Outcome:
    made: list[Hold] = field(default_factory=list)
    removed: list[Hold] = field(default_factory=list)


def reconcile(
    make: list[Hold],
    remove: list[Hold],
    unconfirmed: list[Hold],
    outlook: Outlook,
    ledger: Ledger,
    tz: ZoneInfo,
    outcome: Outcome,
) -> None:
    """Bring the work calendar to the plan, one week at a time. Stops at the first failure.

    Nothing is deleted unless the ledger recorded the bot making it, and the record
    goes before the click, so a delete that fails half-way is never tried again on
    whatever is left. A hold is recorded before Save, unconfirmed, and confirmed once
    the week view shows it; while one stays unconfirmed nothing more is made. An
    event that was there already is recorded as made by hand: it counts as there,
    so no run opens a browser for it again, and it is never deleted.
    """
    weeks: dict[date, tuple[list[Hold], list[Hold], list[Hold]]] = {}
    for slot, group in enumerate((unconfirmed, make, remove)):
        for hold in group:
            week = monday(hold.start.astimezone(tz).date())
            weeks.setdefault(week, ([], [], []))[slot].append(hold)

    for week in sorted(weeks, key=lambda w: (not weeks[w][0], w)):
        pending, adds, drops = weeks[week]
        seen = outlook.seen(week)
        if seen is None:
            if pending or drops:
                raise HoldsError(
                    f"the week of {week:%d-%m} shows no events at all, so it cannot say "
                    "which holds are there"
                )
            seen = set()
        for hold in pending:
            if hold not in seen:
                raise Unconfirmed(hold, tz)
            ledger.confirm(hold)
        for hold in adds:
            if hold in seen:
                ledger.remember(hold, by_hand=True)
                continue
            ledger.remember(hold)
            outlook.create(hold)
            ledger.confirm(hold)
            outcome.made.append(hold)
        for hold in drops:
            ledger.forget(hold)
            if hold in seen:
                outlook.delete(hold)
                outcome.removed.append(hold)

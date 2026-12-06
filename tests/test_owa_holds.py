"""Finding and making holds in Outlook Web, without Outlook.

The labels follow the structure calendar_owa reads from the live week view; the
times, dates and subjects in them are invented.
"""

from __future__ import annotations

from datetime import date, datetime, time
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import pytest

from afas_declaraties import owa_holds
from afas_declaraties.holds import Hold, HoldsError
from afas_declaraties.owa_holds import OutlookHolds, compose_url, parse_hold_label

AMS = ZoneInfo("Europe/Amsterdam")
MON = date(2026, 12, 7)


def at(day: date, h: int, m: int = 0) -> datetime:
    return datetime.combine(day, time(h, m), AMS)


def test_the_compose_link_carries_the_subject_and_utc_times():
    url = compose_url(Hold(at(MON, 9), at(MON, 10, 30), "Out & about"))
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == owa_holds.COMPOSE_URL
    assert "startdt=2026-12-07T08:00:00Z" in parts.query
    assert "subject=Out%20%26%20about" in parts.query
    assert parse_qs(parts.query) == {
        "subject": ["Out & about"],
        "startdt": ["2026-12-07T08:00:00Z"],
        "enddt": ["2026-12-07T09:30:00Z"],
    }


def test_summer_times_go_out_two_hours_earlier():
    url = compose_url(Hold(at(date(2026, 7, 6), 9), at(date(2026, 7, 6), 10), "Busy"))
    assert "startdt=2026-07-06T07:00:00Z" in url


@pytest.mark.parametrize(
    "label, start, end",
    [
        ("Busy, 9:00 AM to 10:30 AM, Monday, December 7, 2026, Busy", (9, 0), (10, 30)),
        ("Busy, 11:30 AM to 12:15 PM, Monday, December 7, 2026, Busy", (11, 30), (12, 15)),
        ("Busy, 13:00 to 14:00, Monday, December 7, 2026, Busy", (13, 0), (14, 0)),
        ("Busy, 4:30 PM to 5:30 PM, Monday, December 7, 2026", (16, 30), (17, 30)),
    ],
)
def test_a_hold_label_gives_its_times(label, start, end):
    assert parse_hold_label(label, ["Busy"], AMS) == Hold(at(MON, *start), at(MON, *end), "Busy")


@pytest.mark.parametrize(
    "label",
    [
        "Busy, 9:00 AM to 10:00 AM, Monday, December 7, 2026, Busy, Recurring event",
        "Busy, all day event, Monday, December 7, 2026, Busy",
        "Busy family, 9:00 AM to 10:00 AM, Monday, December 7, 2026, Busy",
        "Busy, then more, 9:00 AM to 10:00 AM, Monday, December 7, 2026, Busy",
        "Standup, 9:00 AM to 10:00 AM, Monday, December 7, 2026, By A Colleague, Busy",
        "Busy, 11:00 PM to 1:00 AM, Monday, December 7, 2026, Busy",
    ],
)
def test_anything_else_is_not_a_hold(label):
    assert parse_hold_label(label, ["Busy"], AMS) is None


def test_every_subject_the_bot_used_is_recognised():
    label = "Blocked, 9:00 AM to 10:00 AM, Monday, December 7, 2026, Busy"
    assert parse_hold_label(label, ["Busy", "Blocked"], AMS).subject == "Blocked"


def test_a_label_is_matched_exactly_even_with_quotes_in_it():
    assert owa_holds._css_string('Busy "x" \\ y') == '"Busy \\"x\\" \\\\ y"'


class FakePage:
    def __init__(self, labels):
        self.labels = labels

    def evaluate(self, _js):
        return self.labels


HEADER = "December 7 – 11, 2026, Jump to a specific date or date range."
MEETING = "Standup, 9:00 AM to 9:15 AM, Tuesday, December 8, 2026, By A Colleague, Busy"


def outlook(monkeypatch, labels, degraded=False):
    monkeypatch.setattr(owa_holds, "read_week", lambda page, week, **kw: ([], degraded))
    return OutlookHolds(FakePage(labels), ["Busy"], AMS)


def test_seen_reports_the_holds_in_that_week_only(monkeypatch):
    labels = [
        HEADER,
        MEETING,
        "Busy, 9:00 AM to 10:00 AM, Monday, December 7, 2026, Busy",
        "Busy, 9:00 AM to 10:00 AM, Monday, December 14, 2026, Busy",
    ]
    assert outlook(monkeypatch, labels).seen(MON) == {Hold(at(MON, 9), at(MON, 10), "Busy")}


def test_a_week_with_no_events_at_all_says_so_instead_of_none_found(monkeypatch):
    assert outlook(monkeypatch, [HEADER]).seen(MON) is None
    assert outlook(monkeypatch, [HEADER, MEETING]).seen(MON) == set()


def test_a_week_outlook_could_not_show_raises(monkeypatch):
    with pytest.raises(HoldsError):
        outlook(monkeypatch, [HEADER], degraded=True).seen(MON)

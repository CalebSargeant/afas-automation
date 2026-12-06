"""`holds` with iCloud, the ledger, Slack and Outlook faked.

A dry run touches nothing in Outlook and says each plan once. A run whose plan
matches what the bot recorded opens no browser at all.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import date, datetime, time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from icalendar import Calendar

from afas_declaraties import cli, holds

AMS = ZoneInfo("Europe/Amsterdam")
MON = date(2026, 12, 7)


def at(h: int, m: int = 0) -> datetime:
    return datetime.combine(MON, time(h, m), AMS)


def frozen(moment: datetime):
    class Now(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz)

    return Now


def dentist(start: str = "090000", end: str = "100000") -> list:
    text = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\nBEGIN:VEVENT\r\nUID:a\r\n"
        "SUMMARY:Dentist\r\nLOCATION:Somewhere private\r\n"
        f"DTSTART;TZID=Europe/Amsterdam:20261207T{start}\r\n"
        f"DTEND;TZID=Europe/Amsterdam:20261207T{end}\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    return Calendar.from_ical(text).walk("VEVENT")


def row(start: datetime, end: datetime, confirmed=True, by_hand=False) -> dict:
    return {
        "subject": "Busy",
        "starts_at": start,
        "ends_at": end,
        "confirmed_at": start if confirmed else None,
        "by_hand": by_hand,
    }


def calendar_read(events):
    """Answers the way CalDAV does: only events that overlap the window asked for."""

    def read(username, password, name, start, end):
        return [e for e in events if e["DTEND"].dt > start and e["DTSTART"].dt < end]

    return read


class FakeStore:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.said: set[str] = set()
        self.calls: list[tuple] = []

    @contextmanager
    def connect(self, dsn):
        yield object()

    def ensure_schema(self, conn):
        pass

    def forget_holds_before(self, conn, moment):
        self.rows = [r for r in self.rows if r["ends_at"] > moment]

    def holds_between(self, conn, start, end):
        return [r for r in self.rows if r["ends_at"] > start and r["starts_at"] < end]

    def remember_hold(self, conn, hold, by_hand=False):
        self.calls.append(("by hand" if by_hand else "remember", hold))

    def confirm_hold(self, conn, hold):
        self.calls.append(("confirm", hold))

    def forget_hold(self, conn, hold):
        self.calls.append(("forget", hold))

    def forget_unconfirmed_holds(self, conn):
        self.calls.append(("forget unconfirmed",))
        return 1

    @contextmanager
    def browser_lock(self, conn):
        yield True

    def interaction_seen(self, conn, key):
        return key in self.said

    def claim_slack_interaction(self, conn, key, kind, actor):
        self.said.add(key)
        return True


class FakeOutlook:
    def __init__(self, page, subjects, tz, answer_sign_in=None):
        self.there: set = set()

    def seen(self, week):
        return set(self.there)

    def create(self, hold):
        self.there.add(hold)

    def delete(self, hold):
        self.there.discard(hold)


@pytest.fixture
def cfg():
    return SimpleNamespace(
        database_url="postgresql://x/y",
        timezone="Europe/Amsterdam",
        holds_dry_run=True,
        holds_days=21,
        holds_work_hours=(time(8, 30), time(17, 30)),
        holds_office_days=frozenset(),
        holds_office_stop=time(16, 30),
        holds_subject="Busy",
        icloud_username="someone@example.invalid",
        icloud_app_password="app-password",
        family_calendar="Family",
        require_holds=lambda: None,
        insite_host="portal.example.invalid",
        profile_dir="/tmp/profile",
        op_item="item",
        op_vault="vault",
    )


@pytest.fixture
def world(monkeypatch):
    w = SimpleNamespace(told=[], alerts=[], sessions=0, events=dentist())
    monkeypatch.setattr(cli, "datetime", frozen(at(7)))
    monkeypatch.setattr(cli, "notify", lambda cfg, text: w.told.append(text) or True)
    monkeypatch.setattr(cli, "alert", lambda cfg, text: w.alerts.append(text) or True)
    monkeypatch.setattr(cli.family_calendar, "read", lambda *a, **k: w.events)
    monkeypatch.setattr(cli, "OutlookHolds", FakeOutlook)

    @contextmanager
    def session(host, **kw):
        w.sessions += 1
        yield (object(), object())

    monkeypatch.setattr(cli, "open_session", session)
    return w


def run(cfg, **kw):
    args = argparse.Namespace(days=None, forget_unconfirmed=False, **kw)
    return cli.cmd_holds(cfg, args)


def test_a_dry_run_posts_its_plan_once_and_opens_no_browser(cfg, world, monkeypatch):
    store = FakeStore()
    monkeypatch.setattr(cli, "store", store)
    assert run(cfg) == 0
    assert run(cfg) == 0
    assert world.told == [
        ":test_tube: DRY RUN: work calendar holds would make 1: Mon 07-12 09:00-10:00. "
        "Nothing in Outlook was touched."
    ]
    assert world.sessions == 0 and store.calls == []


def test_family_details_never_reach_slack(cfg, world, monkeypatch):
    monkeypatch.setattr(cli, "store", FakeStore())
    run(cfg)
    assert not any("Dentist" in t or "private" in t for t in world.told)


def test_a_plan_the_ledger_already_matches_opens_no_browser(cfg, world, monkeypatch):
    monkeypatch.setattr(cli, "store", FakeStore([row(at(9), at(10))]))
    cfg.holds_dry_run = False
    assert run(cfg) == 0
    assert world.sessions == 0 and world.told == [] and world.alerts == []


def test_a_hold_that_is_over_is_left_alone(cfg, world, monkeypatch):
    monkeypatch.setattr(cli, "datetime", frozen(at(12)))
    monkeypatch.setattr(cli, "store", FakeStore())
    assert run(cfg) == 0
    assert world.told == []


def test_a_running_hold_keeps_the_events_that_ended_this_morning(cfg, world, monkeypatch):
    monkeypatch.setattr(cli, "datetime", frozen(at(12, 30)))
    events = [*dentist("110000", "120000"), *dentist("120000", "130000")]
    monkeypatch.setattr(cli.family_calendar, "read", calendar_read(events))
    monkeypatch.setattr(cli, "store", FakeStore([row(at(11), at(13))]))
    cfg.holds_dry_run = False
    assert run(cfg) == 0
    assert world.sessions == 0 and world.told == []


def test_a_hand_made_event_needs_no_browser_and_is_only_forgotten(cfg, world, monkeypatch):
    stale = row(at(14), at(15), by_hand=True)
    store = FakeStore([row(at(9), at(10), by_hand=True), stale])
    monkeypatch.setattr(cli, "store", store)
    cfg.holds_dry_run = False
    assert run(cfg) == 0
    assert store.calls == [("forget", holds.Hold(at(14), at(15), "Busy"))]
    assert world.sessions == 0 and world.told == []


def test_an_empty_family_calendar_removes_nothing(cfg, world, monkeypatch):
    store = FakeStore([row(at(9), at(10))])
    monkeypatch.setattr(cli, "store", store)
    world.events = []
    cfg.holds_dry_run = False
    assert run(cfg) == 0
    assert run(cfg) == 0
    assert world.sessions == 0 and store.calls == []
    assert len(world.told) == 1 and "came back empty" in world.told[0]


def test_a_live_run_makes_the_hold_and_says_what_it_did(cfg, world, monkeypatch):
    store = FakeStore()
    monkeypatch.setattr(cli, "store", store)
    cfg.holds_dry_run = False
    assert run(cfg) == 0
    made = holds.Hold(at(9), at(10), "Busy")
    assert store.calls == [("remember", made), ("confirm", made)]
    assert world.sessions == 1
    assert world.told == [":calendar: Work calendar holds: made 1: Mon 07-12 09:00-10:00."]


def test_a_hold_that_never_showed_up_is_said_once_and_fails_the_job(cfg, world, monkeypatch):
    store = FakeStore([row(at(9), at(10), confirmed=False)])
    monkeypatch.setattr(cli, "store", store)
    cfg.holds_dry_run = False
    assert run(cfg) == 1
    assert run(cfg) == 1
    assert len(world.alerts) == 1 and "holds --forget-unconfirmed" in world.alerts[0]
    assert store.calls == []


def test_forget_unconfirmed_lifts_the_stop(cfg, world, monkeypatch):
    store = FakeStore()
    monkeypatch.setattr(cli, "store", store)
    assert cli.cmd_holds(cfg, argparse.Namespace(days=None, forget_unconfirmed=True)) == 0
    assert store.calls == [("forget unconfirmed",)]

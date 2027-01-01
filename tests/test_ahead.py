"""Claiming a month before it ends, and checking it once the days have passed.

Some months are due before they are over. The rest of the month is then planned
from the weekly pattern, recorded as planned ahead, and built at once. Each day
is compared with the calendar after it has passed: a mismatch is a question,
and a submitted day is never rewritten, because AFAS has no undo.

The Postgres tests are skipped without TEST_DATABASE_URL. The portal is faked.
"""

from __future__ import annotations

import argparse
import os
from contextlib import contextmanager, nullcontext
from datetime import date
from types import SimpleNamespace

import pytest

from afas_declaraties import cli, slackd, store
from afas_declaraties.classify import ClassifierConfig, ahead_mismatch, classify_day, plan_ahead
from afas_declaraties.config import Config, ConfigError
from afas_declaraties.models import (
    DAY_CLAIMS,
    CalendarEvent,
    ClaimType,
    DayClassification,
    Reason,
    Verdict,
)
from afas_declaraties.readback import FiledLine
from afas_declaraties.slack_blocks import (
    AHEAD,
    CORRECT,
    SEP,
    approval_card,
    parse_ahead_value,
    weekly_digest,
)

DSN = os.environ.get("TEST_DATABASE_URL", "")
pg = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL is not set")

CC = ClassifierConfig(
    booking_organisers=("desk",),
    booking_subject_prefixes=("Booking",),
    excluded_dates=frozenset({date(2026, 12, 24), date(2026, 12, 25)}),
)
MON_THU = frozenset({0, 3})
MON, TUE, WED, THU = (date(2026, 12, d) for d in (14, 15, 16, 17))


def booking(day):
    return CalendarEvent(day, "Booking: desk", all_day=True, show_as="free", organiser="desk")


def leave(day):
    return CalendarEvent(day, "Leave", all_day=True, show_as="oof")


# --- the plan --------------------------------------------------------------------


@pytest.mark.parametrize("day, verdict", [(MON, Verdict.OFFICE), (WED, Verdict.HOME)])
def test_a_day_ahead_follows_the_weekly_pattern_not_the_bookings(day, verdict):
    """Bookings may not exist yet that far ahead, and one on a home day is not a plan."""
    planned = plan_ahead(day, [booking(WED)], config=CC, office_weekdays=MON_THU)
    assert (planned.verdict, planned.reasons) == (verdict, [Reason.PLANNED_AHEAD])


@pytest.mark.parametrize(
    "day, events, degraded",
    [
        (THU, [leave(THU)], False),
        (date(2026, 12, 24), [], False),
        (date(2026, 12, 19), [], False),
        (MON, [], True),
    ],
    ids=["leave", "excluded", "weekend", "unreadable calendar"],
)
def test_a_day_off_or_unknown_is_not_claimed_ahead(day, events, degraded):
    assert (
        plan_ahead(day, events, config=CC, office_weekdays=MON_THU, calendar_degraded=degraded)
        is None
    )


@pytest.mark.parametrize(
    "claimed, events, found",
    [
        (ClaimType.COMMUTE, [booking(MON)], None),
        (ClaimType.HOME, [], None),
        (ClaimType.COMMUTE, [], "no desk booking"),
        (ClaimType.HOME, [booking(MON)], "a desk booking"),
        (ClaimType.COMMUTE, [leave(MON)], "leave or a day off"),
    ],
)
def test_what_the_calendar_shows_against_a_day_claimed_ahead(claimed, events, found):
    assert ahead_mismatch(claimed, classify_day(MON, events, config=CC)) == found


def test_an_unreadable_calendar_is_no_mismatch():
    seen = classify_day(MON, [], config=CC, calendar_degraded=True)
    assert ahead_mismatch(ClaimType.COMMUTE, seen) is None


def test_the_booking_weekdays_are_read_by_name(monkeypatch):
    for name, value in {
        "DATABASE_URL": "postgresql://x/y",
        "INSITE_HOST": "portal.example.invalid",
        "COMMUTE_PAGE_PATH": "/c",
        "HOME_PAGE_PATH": "/h",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.setenv("BOOKING_WEEKDAYS", "Mon, thu")
    assert Config.from_env().booking_weekdays == MON_THU
    monkeypatch.setenv("BOOKING_WEEKDAYS", "monday")
    with pytest.raises(ConfigError, match="not monday"):
        Config.from_env()


# --- Slack -----------------------------------------------------------------------


def test_the_card_says_which_days_are_claimed_ahead():
    blocks = approval_card(
        year=2026,
        period=12,
        claim_type=ClaimType.COMMUTE,
        days=[date(2026, 12, 10), MON, THU],
        digest="d",
        unresolved=[],
        dry_run=False,
        ahead=[MON, THU],
    )
    assert blocks[0]["text"]["text"] == "Commute claim — 12/2026 (claimed ahead)"
    assert "*Claimed ahead* (2): 14-12, 17-12" in str(blocks)
    approve = next(b for b in blocks if b["type"] == "actions")["elements"][0]
    assert "2 of them claimed ahead" in approve["confirm"]["text"]["text"]


def test_the_digest_offers_to_claim_the_rest_of_the_month():
    rows = [{"day": MON, "claim_type": "commute", "state": "planned", "reasons": []}]
    actions = weekly_digest(rows, week_start=MON, ahead=(2026, 12))[-1]["elements"]
    assert [b["action_id"] for b in actions] == [CORRECT, AHEAD]
    assert actions[1]["text"]["text"] == "Claim the rest of December now"
    assert parse_ahead_value(actions[1]["value"]) == (2026, 12)
    plain = weekly_digest(rows, week_start=MON)[-1]["elements"]
    assert [b["action_id"] for b in plain] == [CORRECT]


@pytest.mark.parametrize("raw", ["2026", f"2026{SEP}13", f"x{SEP}1", f"2026{SEP}1{SEP}x"])
def test_a_month_value_it_cannot_read_is_refused(raw):
    with pytest.raises(ValueError):
        parse_ahead_value(raw)


class FakeApp:
    def __init__(self):
        self.handlers = {}

    def action(self, key):
        def wrap(fn):
            self.handlers[key] = fn
            return fn

        return wrap

    def view(self, key):
        return lambda fn: fn


class FakeClient:
    def __init__(self):
        self.posted = []

    def chat_postMessage(self, **kw):
        self.posted.append(kw["text"])

    def chat_postEphemeral(self, **kw):
        self.posted.append(kw["text"])


@pytest.fixture
def ahead_click(monkeypatch):
    app, asked, seen = FakeApp(), [], set()
    monkeypatch.setattr(slackd, "App", lambda **kw: app)
    monkeypatch.setattr(slackd, "_touch_heartbeat", lambda: None)

    class FakeStore:
        connect = staticmethod(lambda dsn: nullcontext(object()))
        period_end = staticmethod(store.period_end)

        @staticmethod
        def claim_slack_interaction(conn, key, kind, actor):
            fresh = key not in seen
            seen.add(key)
            return fresh

        @staticmethod
        def request_ahead(conn, year, period, actor):
            asked.append((year, period, actor))

    monkeypatch.setattr(slackd, "store", FakeStore)
    cfg = SimpleNamespace(
        slack_bot_token="xoxb-x",
        slack_app_token="xapp-x",
        slack_signing_secret="",
        slack_channel="C1",
        database_url="postgresql://x/y",
        approver_ids=frozenset({"U1"}),
        require_slack=lambda: None,
    )
    slackd.build_app(cfg)

    def click(user="U1", month=(2099, 12), trigger="T-1"):
        client = FakeClient()
        body = {
            "user": {"id": user},
            "trigger_id": trigger,
            "channel": {"id": "C1"},
            "message": {"ts": "1.0"},
            "actions": [{"value": f"{month[0]}{SEP}{month[1]}"}],
        }
        app.handlers[AHEAD](ack=lambda: None, body=body, client=client)
        return client.posted

    return click, asked


def test_a_click_asks_for_the_month_once(ahead_click):
    click, asked = ahead_click
    assert "asked to claim the rest of 12/2099 ahead" in click()[0]
    assert click() == [], "a replayed click asks nothing twice"
    assert asked == [(2099, 12, "U1")]


def test_only_an_approver_can_claim_ahead(ahead_click):
    click, asked = ahead_click
    assert click(user="U2") == ["You are not on the approver list."]
    assert asked == []


def test_a_month_that_is_over_is_not_claimed_ahead(ahead_click):
    click, asked = ahead_click
    assert "is over" in click(month=(2020, 1))[0]
    assert asked == []


# --- the run, on Postgres ----------------------------------------------------------


@pytest.fixture
def conn():
    assert "test" in DSN, "this test drops tables; point it at a throwaway database"
    with store.connect(DSN) as c:
        with c.cursor() as cur:
            cur.execute(
                "DROP TABLE IF EXISTS ahead_request, claim_day, submission, slack_interaction"
            )
        c.commit()
        store.ensure_schema(c)
        yield c


@pytest.fixture
def cfg():
    return SimpleNamespace(
        database_url=DSN,
        insite_host="portal.example.invalid",
        commute_page="/forms/woon-werk",
        home_page="/forms/thuiswerk",
        claims_page="/claims",
        profile_dir="/tmp/profile",
        op_item="item",
        op_vault="vault",
        dry_run=False,
        trips_enabled=False,
        parking_form="",
        slack_bot_token="",
        slack_channel="C1",
        approver_ids=frozenset(),
        calendar_source="mcp",
        booking_organisers=CC.booking_organisers,
        booking_prefixes=CC.booking_subject_prefixes,
        leave_prefixes=CC.leave_subject_prefixes,
        excluded_dates=CC.excluded_dates,
        booking_weekdays=MON_THU,
    )


class Portal:
    """The calendar, the claim list and the forms, as the lifecycle tests fake them."""

    def __init__(self, monkeypatch, events=()):
        self.events = list(events)
        self.lines: list[FiledLine] = []
        self.rows: list[date] = []
        self.claim_type = ClaimType.COMMUTE
        self.cards: list[list[dict]] = []
        self.said: list[str] = []
        self.alerts: list[str] = []
        self.sessions = 0

        @contextmanager
        def session(host, **kw):
            self.sessions += 1
            yield (object(), object())

        def fill(cfg, page, path, days):
            self.claim_type = ClaimType.COMMUTE if path == cfg.commute_page else ClaimType.HOME
            self.rows = list(days)

        def create(page, *, dry_run):
            if not dry_run:
                self.lines += [FiledLine(d, "Medewerker", self.claim_type) for d in self.rows]
            return not dry_run

        slack = SimpleNamespace(chat_postMessage=lambda **kw: self.cards.append(kw["blocks"]))
        monkeypatch.setattr(cli, "_read_calendar", lambda cfg, start, end: (self.events, set(), ""))
        monkeypatch.setattr(cli, "open_session", session)
        monkeypatch.setattr(cli, "read_lines", lambda *a, **kw: list(self.lines))
        monkeypatch.setattr(cli, "_fill_rows", fill)
        monkeypatch.setattr(cli, "create_draft", create)
        monkeypatch.setattr(cli, "_slack", lambda cfg: slack)
        monkeypatch.setattr(cli, "alert", lambda cfg, text: self.alerts.append(text) or True)
        monkeypatch.setattr(cli, "notify", lambda cfg, text: self.said.append(text) or True)


def ask(cfg, period="2026-12"):
    return cli.cmd_ahead(cfg, argparse.Namespace(run=False, period=period, actor="U1"))


def ledger(conn):
    return {r["day"]: r for r in store.days_between(conn, date(2026, 12, 1), date(2026, 12, 31))}


def request_state(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT state FROM ahead_request")
        return [r["state"] for r in cur.fetchall()]


@pg
def test_the_rest_of_a_month_is_planned_from_the_pattern_and_built(conn, cfg, monkeypatch):
    store.record_day(conn, DayClassification(date(2026, 12, 1), Verdict.OFFICE))
    store.apply_override(conn, TUE, None, actor="U1")
    portal = Portal(monkeypatch, [leave(date(2026, 12, 23))])

    store.request_ahead(conn, 2026, 12, "U1")
    assert cli._run_ahead(cfg, MON) == 0

    days = ledger(conn)
    ahead = {d for d, r in days.items() if Reason.PLANNED_AHEAD in r["reasons"]}
    office = sorted(d.day for d in ahead if days[d]["claim_type"] == "commute")
    assert office == [14, 17, 21, 28, 31], "Mondays and Thursdays"
    assert sorted(d.day for d in ahead) == [14, 16, 17, 18, 21, 22, 28, 29, 30, 31]
    assert days[TUE]["claim_type"] is None, "a day already decided stays as it is"
    assert "Left until they have passed: 23-12-2026, 24-12-2026, 25-12-2026" in portal.said[0]

    commute, home = (store.get_submission(conn, 2026, 12, ct) for ct in DAY_CLAIMS)
    assert (commute["state"], commute["line_count"]) == ("awaiting_approval", 6)
    assert (home["state"], home["line_count"]) == ("awaiting_approval", 5)
    titles = [blocks[0]["text"]["text"] for blocks in portal.cards]
    assert titles == [
        "Commute claim — 12/2026 (claimed ahead)",
        "Work-from-home claim — 12/2026 (claimed ahead)",
    ]
    assert "*Claimed ahead* (5): 14-12, 17-12, 21-12, 28-12, 31-12" in str(portal.cards[0])
    assert request_state(conn) == ["done"]
    assert cli._run_ahead(cfg, MON) == 0 and portal.sessions == 1, "asked once, built once"


@pg
def test_a_day_claimed_ahead_that_went_otherwise_is_asked_about(conn, cfg, monkeypatch):
    for day, verdict in ((MON, Verdict.OFFICE), (WED, Verdict.HOME), (THU, Verdict.OFFICE)):
        store.record_day(conn, DayClassification(day, verdict, [Reason.PLANNED_AHEAD]))
    store.record_day(conn, DayClassification(TUE, Verdict.HOME, [Reason.PLANNED_AHEAD]))
    store.mark_days_state(conn, [THU], cli.DayState.SUBMITTED)
    portal = Portal(monkeypatch, [booking(WED)])

    def classify():
        args = argparse.Namespace(since=MON.isoformat(), until=THU.isoformat(), window=9)
        assert cli.cmd_classify(cfg, args) == 0

    classify()
    days = ledger(conn)
    assert days[MON]["state"] == "needs_input", "office claimed, no booking"
    assert days[WED]["state"] == "needs_input", "home claimed, booked a desk"
    assert days[MON]["reasons"] == ["planned_ahead", "ahead_mismatch"]
    assert (days[TUE]["state"], days[TUE]["reasons"]) == ("planned", ["planned_ahead"])
    assert (days[THU]["state"], days[THU]["reasons"]) == ("submitted", ["planned_ahead"])
    assert len(portal.alerts) == 3
    assert "AFAS has no undo: correct it with your manager" in portal.alerts[2]

    classify()
    assert len(portal.alerts) == 3, "asked once"
    assert ledger(conn)[THU]["state"] == "submitted", "a submitted day is never rewritten"


@pg
def test_a_drafted_day_claimed_ahead_that_went_otherwise_cannot_be_approved(conn, cfg, monkeypatch):
    """The live case: the ahead job drafts every day at once, so the mismatch finds `drafted`."""
    store.record_day(conn, DayClassification(MON, Verdict.OFFICE, [Reason.PLANNED_AHEAD]))
    store.mark_days_state(conn, [MON], cli.DayState.DRAFTED)
    digest = store.lines_digest([MON], ClaimType.COMMUTE)
    store.upsert_submission(conn, 2026, 12, ClaimType.COMMUTE, digest, 1, "awaiting_approval")
    portal = Portal(monkeypatch, [booking(TUE)])

    args = argparse.Namespace(since=MON.isoformat(), until=MON.isoformat(), window=9)
    assert cli.cmd_classify(cfg, args) == 0

    day = ledger(conn)[MON]
    assert (day["state"], day["reasons"]) == ("needs_input", ["planned_ahead", "ahead_mismatch"])
    assert store.claimable_days(conn, 2026, 12, ClaimType.COMMUTE) == []
    assert store.get_submission(conn, 2026, 12, ClaimType.COMMUTE)["state"] == "awaiting_approval"
    ok, why = store.approve_submission(conn, 2026, 12, ClaimType.COMMUTE, digest, "U1")
    assert not ok and "the claim changed" in why, "the old card can no longer approve it"
    assert len(portal.alerts) == 1
    assert "still on the draft in AFAS; delete that draft" in portal.alerts[0]


@pg
def test_a_failed_run_is_not_retried_until_asked_again(conn, cfg, monkeypatch):
    portal = Portal(monkeypatch)

    def broken(*a, **kw):
        raise RuntimeError("calendar exploded")

    monkeypatch.setattr(cli, "_plan_ahead", broken)
    store.request_ahead(conn, 2026, 12, "U1")
    assert cli._run_ahead(cfg, MON) == 0
    assert request_state(conn) == ["failed"]
    assert "claiming 12/2026 ahead failed" in portal.alerts[0]

    assert cli._run_ahead(cfg, MON) == 0
    assert len(portal.alerts) == 1 and portal.sessions == 0, "nothing ran on its own"
    store.request_ahead(conn, 2026, 12, "U1")
    assert request_state(conn) == ["pending"]


@pg
def test_a_request_whose_build_failed_is_marked_failed(conn, cfg, monkeypatch):
    Portal(monkeypatch, [leave(date(2026, 12, 23))])
    monkeypatch.setattr(cli, "cmd_build", lambda cfg, args: 1)
    store.request_ahead(conn, 2026, 12, "U1")
    assert cli._run_ahead(cfg, MON) == 1
    assert request_state(conn) == ["failed"]


@pg
def test_without_booking_weekdays_a_request_waits(conn, cfg, monkeypatch):
    portal = Portal(monkeypatch)
    cfg.booking_weekdays = frozenset()
    store.request_ahead(conn, 2026, 12, "U1")
    assert cli._run_ahead(cfg, MON) == 2 and cli._run_ahead(cfg, MON) == 2
    assert len(portal.alerts) == 1 and "BOOKING_WEEKDAYS" in portal.alerts[0]
    assert request_state(conn) == ["pending"]


@pg
def test_a_month_that_is_over_cannot_be_asked_for(conn, cfg):
    assert ask(cfg, "2020-01") == 1
    assert request_state(conn) == []


@pg
def test_a_calendar_that_cannot_be_read_builds_nothing(conn, cfg, monkeypatch):
    """Leave could hide on an unread day, so half a month is not claimed."""
    portal = Portal(monkeypatch)
    week = {date(2026, 12, d) for d in range(21, 26)}
    monkeypatch.setattr(cli, "_read_calendar", lambda cfg, start, end: ([], week, ""))
    store.request_ahead(conn, 2026, 12, "U1")
    assert cli._run_ahead(cfg, MON) == 0
    assert portal.sessions == 0 and request_state(conn) == ["failed"]
    assert ledger(conn) == {}, "nothing planned either"
    assert "could not be read, or showed nothing at all, for 21-12-2026" in portal.alerts[0]

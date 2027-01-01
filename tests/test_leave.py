"""How calendar leave becomes AFAS leave requests.

A request asks for paid leave, so the planner must never ask twice for the same
day, never turn a standing weekly day off into a string of holidays, and never
cut a holiday short because the calendar read stopped in the middle of it.
"""

from __future__ import annotations

import argparse
import os
from contextlib import contextmanager, nullcontext
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from afas_declaraties import cli, slackd, store
from afas_declaraties.leave import Series, days, plan
from afas_declaraties.models import CalendarEvent
from afas_declaraties.slack_blocks import LEAVE_APPROVE, LEAVE_REJECT, leave_card, series_card

DSN = os.environ.get("TEST_DATABASE_URL", "")
pg = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL is not set")

START = date(2031, 1, 2)
END = START + timedelta(weeks=26)


def weekly(first: date, last: date) -> set[date]:
    return {first + timedelta(weeks=n) for n in range((last - first).days // 7 + 1)}


WEDNESDAYS = weekly(date(2031, 1, 8), date(2031, 10, 29))
HOLIDAY = set(days(date(2031, 3, 10), date(2031, 3, 14)))


def row(id, first, last, state, kind="range", weekday=None, open_ended=False):
    return {
        "id": id,
        "kind": kind,
        "first_day": first,
        "last_day": last,
        "state": state,
        "weekday": weekday,
        "open_ended": open_ended,
    }


def test_a_weekly_day_off_is_one_series_and_a_holiday_around_it_splits():
    p = plan(WEDNESDAYS | HOLIDAY, set(), [], START, END)

    assert p.series == [Series(2, date(2031, 1, 8), date(2031, 7, 2), open_ended=True)]
    assert p.ranges == [
        (date(2031, 3, 10), date(2031, 3, 11)),
        (date(2031, 3, 13), date(2031, 3, 14)),
    ]


def test_a_long_holiday_is_one_request_not_a_series():
    leave = set(days(date(2031, 3, 10), date(2031, 3, 28)))

    p = plan(leave, set(), [], START, END)

    assert p.series == []
    assert p.ranges == [(date(2031, 3, 10), date(2031, 3, 28))]


def test_a_holiday_that_reaches_the_horizon_waits():
    leave = set(days(date(2031, 6, 23), date(2031, 6, 24))) | set(days(date(2031, 6, 30), END))

    assert plan(leave, set(), [], START, END).ranges == [(date(2031, 6, 23), date(2031, 6, 24))]


def test_an_open_request_stays_while_the_calendar_agrees_and_goes_stale_when_not():
    leave = set(days(date(2031, 3, 10), date(2031, 3, 11))) | set(
        days(date(2031, 3, 13), date(2031, 3, 17))
    )
    rows = [
        row(1, date(2031, 3, 10), date(2031, 3, 11), "awaiting_approval"),
        row(2, date(2031, 3, 13), date(2031, 3, 14), "approved"),
    ]

    p = plan(leave, set(), rows, START, END)

    assert p.stale == [2]
    assert p.ranges == [(date(2031, 3, 13), date(2031, 3, 17))]


def test_days_afas_holds_or_a_human_turned_down_are_not_asked_for_again():
    rows = [row(1, date(2031, 3, 10), date(2031, 3, 11), "rejected")]

    p = plan(HOLIDAY, {date(2031, 3, 13)}, rows, START, END)

    assert p.ranges == [
        (date(2031, 3, 12), date(2031, 3, 12)),
        (date(2031, 3, 14), date(2031, 3, 14)),
    ]


def test_the_last_weeks_of_a_known_series_never_become_holidays():
    known = row(1, date(2031, 1, 8), date(2031, 10, 29), "posted", "weekly", 2)
    start = date(2031, 10, 16)

    p = plan(WEDNESDAYS, set(), [known], start, start + timedelta(weeks=26))

    assert (p.ranges, p.series, p.moved) == ([], [], [])


def test_a_series_that_runs_on_moves_its_row_and_one_that_ends_says_so():
    known = row(1, date(2031, 1, 8), date(2031, 7, 2), "posted", "weekly", 2, open_ended=True)
    start = date(2031, 1, 9)

    later = plan(WEDNESDAYS, set(), [known], start, date(2031, 7, 10))
    final = plan(WEDNESDAYS, set(), [known], start, date(2031, 11, 30))

    assert later.series == [] and later.moved == [
        (1, Series(2, date(2031, 1, 15), date(2031, 7, 9), open_ended=True))
    ]
    assert final.moved == [(1, Series(2, date(2031, 1, 15), date(2031, 10, 29), open_ended=False))]
    assert plan(WEDNESDAYS, set(), [known], start, END).moved == []


# --- the cards -----------------------------------------------------------------------


def test_a_leave_card_files_or_rejects_that_one_request():
    blocks = leave_card(
        row_id=7,
        first=date(2031, 3, 10),
        last=date(2031, 3, 11),
        days=2,
        hours="16,00",
        balance="120,00",
    )

    actions = next(b for b in blocks if b["type"] == "actions")["elements"]
    assert [(a["action_id"], a["value"]) for a in actions] == [
        (LEAVE_APPROVE, "7"),
        (LEAVE_REJECT, "7"),
    ]
    assert "16,00 hours" in actions[0]["confirm"]["text"]["text"]


def test_the_weekly_parental_day_says_where_to_file_it_and_that_hr_needs_nothing_first():
    blocks = series_card(
        first=date(2031, 1, 8),
        last=date(2031, 7, 2),
        weekday=2,
        open_ended=True,
        parental=True,
        link="https://portal.example.invalid/parental",
    )

    text = blocks[1]["text"]["text"]
    assert "ouderschapsverlof" in text and "portal.example.invalid/parental" in text
    assert "HR needs to set nothing up first" in text
    assert not any(b["type"] == "actions" for b in blocks), "filed by hand, so no buttons"


def test_without_a_leave_form_nothing_is_read_or_booked():
    assert cli.cmd_leave(SimpleNamespace(leave_page=""), argparse.Namespace()) == 0


# --- the buttons ---------------------------------------------------------------------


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
        self.said, self.updated = [], []

    def chat_postEphemeral(self, **kw):
        self.said.append(kw["text"])

    def chat_update(self, **kw):
        self.updated.append(kw["text"])


@pytest.fixture
def leave_click(monkeypatch):
    app, decided, seen = FakeApp(), [], set()
    waiting = {7}
    monkeypatch.setattr(slackd, "App", lambda **kw: app)
    monkeypatch.setattr(slackd, "_touch_heartbeat", lambda: None)

    class FakeStore:
        connect = staticmethod(lambda dsn: nullcontext(object()))

        @staticmethod
        def claim_slack_interaction(conn, key, kind, actor):
            fresh = key not in seen
            seen.add(key)
            return fresh

        @staticmethod
        def decide_leave(conn, row_id, actor, approve):
            if row_id not in waiting:
                return False
            waiting.discard(row_id)
            decided.append((row_id, actor, approve))
            return True

    monkeypatch.setattr(slackd, "store", FakeStore)
    slackd.build_app(
        SimpleNamespace(
            slack_bot_token="xoxb-x",
            slack_app_token="xapp-x",
            slack_signing_secret="",
            slack_channel="C1",
            database_url="postgresql://x/y",
            approver_ids=frozenset({"U1"}),
            require_slack=lambda: None,
        )
    )

    def click(action=LEAVE_APPROVE, user="U1", row="7", trigger="T-1"):
        client = FakeClient()
        body = {
            "user": {"id": user},
            "trigger_id": trigger,
            "channel": {"id": "C1"},
            "message": {"ts": "1.0", "blocks": []},
            "actions": [{"action_id": action, "value": row}],
        }
        app.handlers[action](ack=lambda: None, body=body, client=client)
        return client

    return click, decided


def test_an_approval_is_recorded_once_and_said_on_the_card(leave_click):
    click, decided = leave_click

    assert "Approved by <@U1>" in click().updated[0]
    replay = click()
    assert (replay.said, replay.updated) == ([], []), "a replayed click does nothing twice"
    assert decided == [(7, "U1", True)]


def test_only_an_approver_can_decide_leave(leave_click):
    click, decided = leave_click

    assert click(user="U2").said == ["You are not on the approver list."]
    assert decided == []


def test_a_request_that_is_no_longer_waiting_is_not_decided(leave_click):
    click, decided = leave_click

    assert "Rejected by" in click(action=LEAVE_REJECT).updated[0]
    assert "no longer waiting" in click(trigger="T-2").said[0]
    assert decided == [(7, "U1", False)]


# --- the run, on Postgres ------------------------------------------------------------

TODAY = date(2031, 1, 16)
TRIP = set(days(date(2031, 3, 10), date(2031, 3, 11)))


@pytest.fixture
def conn():
    assert "test" in DSN, "this test drops tables; point it at a throwaway database"
    with store.connect(DSN) as c:
        with c.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS leave_request, slack_interaction")
        c.commit()
        store.ensure_schema(c)
        yield c


@pytest.fixture
def cfg():
    return SimpleNamespace(
        database_url=DSN,
        insite_host="portal.example.invalid",
        profile_dir="/tmp/profile",
        op_item="item",
        op_vault="vault",
        dry_run=False,
        slack_channel="C1",
        require_slack=lambda: None,
        calendar_source="mcp",
        leave_prefixes=("Leave/verlof",),
        leave_page="/leave/new",
        leave_list_page="/leave/list",
        parental_leave_page="/leave/parental",
        parental_weekdays=frozenset({2}),
        leave_horizon_weeks=26,
    )


class Portal:
    """The calendar, AFAS's leave list and its form, as the leave tests fake them."""

    def __init__(self, monkeypatch, leave=()):
        self.leave = set(leave)
        self.unread: set[date] = set()
        self.afas: list[tuple[date, date]] = []
        self.hours_per_day = 8
        self.click_fails = False
        self.filled: list[tuple[date, date]] = []
        self.filed: list[tuple[date, date]] = []
        self.cards: list[list[dict]] = []
        self.updates: list[str] = []
        self.replies: list[str] = []
        self.alerts: list[str] = []

        class Pinned(cli.date):
            @classmethod
            def today(cls):
                return cls(TODAY.year, TODAY.month, TODAY.day)

        @contextmanager
        def session(host, **kw):
            yield (object(), object())

        def calendar(cfg, start, end):
            events = [CalendarEvent(d, "Leave/verlof", True, "oof") for d in sorted(self.leave)]
            return events, set(self.unread), ""

        def fill(page, url, first, last):
            assert url == "https://portal.example.invalid/leave/new"
            self.filled.append((first, last))
            self.last = (first, last)
            if not self.hours_per_day:
                raise cli.NoLeaveHours("AFAS counts '0:00' hours")
            return f"{self.hours_per_day * len(days(first, last))},00", "120,00"

        def send(page):
            if self.click_fails:
                raise TimeoutError("the click did not come back")
            self.filed.append(self.last)
            self.afas.append(self.last)
            return True

        def post(**kw):
            if "thread_ts" in kw:
                self.replies.append(kw["text"])
            else:
                self.cards.append(kw["blocks"])
            return {"ts": f"{len(self.cards)}.0"}

        slack = SimpleNamespace(
            chat_postMessage=post, chat_update=lambda **kw: self.updates.append(kw["text"])
        )
        monkeypatch.setattr(cli, "date", Pinned)
        monkeypatch.setattr(cli, "_read_calendar", calendar)
        monkeypatch.setattr(cli, "open_session", session)
        monkeypatch.setattr(cli, "read_leave", lambda page, host, path: list(self.afas))
        monkeypatch.setattr(cli, "fill_leave", fill)
        monkeypatch.setattr(cli, "send_leave", send)
        monkeypatch.setattr(cli, "_slack", lambda cfg: slack)
        monkeypatch.setattr(cli, "alert", lambda cfg, text: self.alerts.append(text) or True)


def run(cfg):
    return cli.cmd_leave(cfg, argparse.Namespace())


def requests(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT id, kind, first_day, last_day, state FROM leave_request ORDER BY id")
        return cur.fetchall()


def approve(conn):
    (row,) = [r for r in requests(conn) if r["state"] == "awaiting_approval"]
    assert store.decide_leave(conn, row["id"], "U1", True)
    conn.commit()


@pg
def test_leave_is_asked_for_once_and_filed_only_once_approved(conn, cfg, monkeypatch):
    portal = Portal(monkeypatch, WEDNESDAYS | TRIP)

    assert run(cfg) == 0
    assert run(cfg) == 0
    assert len(portal.cards) == 2, "one request and one weekly series, each asked once"
    assert portal.filed == []
    assert [(r["kind"], r["state"]) for r in requests(conn)] == [
        ("range", "awaiting_approval"),
        ("weekly", "posted"),
    ]

    approve(conn)
    assert run(cfg) == 0
    assert portal.filed == [(date(2031, 3, 10), date(2031, 3, 11))]
    assert "Filed in AFAS" in portal.replies[0]

    assert run(cfg) == 0
    assert portal.filed == [(date(2031, 3, 10), date(2031, 3, 11))], "never filed twice"
    assert [r["state"] for r in requests(conn)] == ["booked", "posted"]
    assert len(portal.cards) == 2


@pg
def test_leave_the_calendar_dropped_is_withdrawn_not_filed(conn, cfg, monkeypatch):
    portal = Portal(monkeypatch, TRIP)
    run(cfg)
    approve(conn)

    portal.leave = set()
    assert run(cfg) == 0

    assert portal.filed == []
    assert [r["state"] for r in requests(conn)] == ["stale"]
    assert "no longer shows this leave" in portal.updates[0]


@pg
def test_a_request_afas_now_counts_differently_is_put_again(conn, cfg, monkeypatch):
    portal = Portal(monkeypatch, TRIP)
    run(cfg)
    approve(conn)

    portal.hours_per_day = 6
    run(cfg)
    assert portal.filed == []
    assert "12,00 hours" in portal.updates[0]

    run(cfg)
    assert [r["state"] for r in requests(conn)] == ["stale", "awaiting_approval"]
    assert len(portal.cards) == 2


@pg
def test_days_afas_counts_no_hours_for_are_neither_asked_for_nor_alerted(conn, cfg, monkeypatch):
    portal = Portal(monkeypatch, TRIP)
    run(cfg)
    approve(conn)

    portal.hours_per_day = 0
    assert run(cfg) == 0
    assert run(cfg) == 0
    cfg.dry_run = True
    assert run(cfg) == 0

    assert (portal.filed, portal.alerts, len(portal.cards)) == ([], [], 1)
    assert [r["state"] for r in requests(conn)] == ["stale"]
    assert "no hours" in portal.updates[0]


@pg
def test_a_click_that_left_no_trace_is_never_filed_again(conn, cfg, monkeypatch):
    portal = Portal(monkeypatch, TRIP)
    run(cfg)
    approve(conn)

    portal.click_fails = True
    assert run(cfg) == 1
    portal.click_fails = False
    run(cfg)

    assert portal.filed == []
    assert [r["state"] for r in requests(conn)] == ["needs_reconciliation"]
    assert len(portal.cards) == 1 and "not filed again" in portal.alerts[0]


@pg
def test_a_calendar_that_cannot_be_read_asks_for_nothing(conn, cfg, monkeypatch):
    portal = Portal(monkeypatch, TRIP)
    portal.unread = {date(2031, 3, 10)}

    assert run(cfg) == 1
    assert (portal.filled, portal.cards, requests(conn)) == ([], [], [])
    assert "Nothing was asked for or filed" in portal.alerts[0]


@pg
def test_a_dry_run_fills_the_form_and_writes_nothing(conn, cfg, monkeypatch):
    portal = Portal(monkeypatch, WEDNESDAYS | TRIP)
    cfg.dry_run = True

    assert run(cfg) == 0
    assert portal.filled == [(date(2031, 3, 10), date(2031, 3, 11))]
    assert (portal.filed, portal.cards, requests(conn)) == ([], [], [])

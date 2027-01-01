"""Business trips by the kilometre: the ledger, the CLI, build, approval and submit.

The form files a trip on its only button, Aanmaken, with no draft behind it. So
build only rehearses each trip and posts the card, the approval is bound to every
value a trip is filed with, and submit sends only what is still exactly that.

The Postgres tests are skipped without TEST_DATABASE_URL. The portal is faked.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import os
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from afas_declaraties import cli, slackd, store
from afas_declaraties.config import Config
from afas_declaraties.models import ClaimType, DayClassification, Reason, Verdict, parse_trip
from afas_declaraties.readback import FiledLine
from afas_declaraties.slack_blocks import (
    ADD_TRIP,
    TRIP_CALLBACK,
    read_trip_modal,
    trip_modal,
    weekly_digest,
)

DSN = os.environ.get("TEST_DATABASE_URL", "")
pg = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL is not set")

SEP_3, SEP_7 = date(2026, 9, 3), date(2026, 9, 7)


def test_a_days_digest_is_what_it_was_before_trips():
    """Cards already in Slack carry the old digest. Changing it would void them all."""
    days = [SEP_7, SEP_3]
    before = hashlib.sha256(b"commute|2026-09-03,2026-09-07").hexdigest()[:16]
    assert store.lines_digest(days, ClaimType.COMMUTE) == before


def test_trips_are_off_unless_switched_on(monkeypatch):
    for name in ("DRY_RUN", "TRIPS_ENABLED", "TRIP_PAGE_PATH"):
        monkeypatch.delenv(name, raising=False)
    for name, value in {
        "DATABASE_URL": "postgresql://x/y",
        "INSITE_HOST": "portal.example.invalid",
        "COMMUTE_PAGE_PATH": "/c",
        "HOME_PAGE_PATH": "/h",
    }.items():
        monkeypatch.setenv(name, value)
    assert Config.from_env().trips_enabled is False
    monkeypatch.setenv("TRIPS_ENABLED", "true")
    monkeypatch.setenv("TRIP_PAGE_PATH", " /trip-form ")
    cfg = Config.from_env()
    assert (cfg.trips_enabled, cfg.trip_page, cfg.dry_run) == (True, "/trip-form", True)


def test_a_typed_trip_is_checked_field_by_field():
    trip, problems = parse_trip(
        "2026-09-03", "42,5", transport="11", origin=" Office ", destination="Venue", purpose="Day"
    )
    assert problems == {}
    assert (trip["day"], trip["km"], trip["origin"]) == (SEP_3, Decimal("42.5"), "Office")
    _, problems = parse_trip(
        "03-09-2026", "4.125", transport="99", origin="", destination="x" * 101, purpose="ok"
    )
    assert set(problems) == {"day", "km", "transport", "origin", "destination"}


# --- the Slack modal -------------------------------------------------------------


def modal_state(**typed):
    fields = {
        "day": {"value": {"selected_date": typed.get("day", "2026-09-03")}},
        "transport": {"value": {"selected_option": {"value": typed.get("transport", "11")}}},
    }
    for name, default in (("origin", "Office"), ("destination", "Venue"), ("km", "42.5")):
        fields[name] = {"value": {"value": typed.get(name, default)}}
    fields["purpose"] = {"value": {"value": typed.get("purpose", "Team day")}}
    return fields


def test_the_trip_modal_asks_for_every_value_a_trip_is_filed_with():
    modal = trip_modal("11")
    assert modal["callback_id"] == TRIP_CALLBACK
    assert [b["block_id"] for b in modal["blocks"]] == [
        "day",
        "origin",
        "destination",
        "km",
        "purpose",
        "transport",
    ]
    assert modal["blocks"][-1]["element"]["initial_option"]["value"] == "11"
    assert "initial_option" not in trip_modal("")["blocks"][-1]["element"]
    assert read_trip_modal(modal_state()) == {
        "day": "2026-09-03",
        "transport": "11",
        "origin": "Office",
        "destination": "Venue",
        "km": "42.5",
        "purpose": "Team day",
    }


def test_the_digest_offers_a_trip_only_when_trips_are_on():
    rows = [{"day": SEP_3, "claim_type": "commute", "state": "planned", "reasons": []}]
    on = weekly_digest(rows, week_start=SEP_3, add_trip=True)[-1]["elements"]
    off = weekly_digest(rows, week_start=SEP_3)[-1]["elements"]
    assert [b["action_id"] for b in on][-1] == ADD_TRIP
    assert ADD_TRIP not in [b["action_id"] for b in off]


class FakeApp:
    def __init__(self):
        self.handlers = {}

    def action(self, key):
        def wrap(fn):
            self.handlers[key] = fn
            return fn

        return wrap

    view = action


@pytest.fixture
def slack(monkeypatch):
    app, recorded, said, opened, seen = FakeApp(), [], [], [], set()
    monkeypatch.setattr(slackd, "App", lambda **kw: app)
    monkeypatch.setattr(slackd, "_touch_heartbeat", lambda: None)

    class FakeStore:
        @staticmethod
        @contextmanager
        def connect(dsn):
            yield object()

        @staticmethod
        def claim_slack_interaction(conn, key, kind, actor):
            fresh = key not in seen
            seen.add(key)
            return fresh

        @staticmethod
        def add_trip(conn, **trip):
            recorded.append(trip)
            return len(recorded)

    client = type(
        "Client",
        (),
        {
            "chat_postMessage": lambda self, **kw: said.append(kw["text"]),
            "chat_postEphemeral": lambda self, **kw: said.append(kw["text"]),
            "views_open": lambda self, **kw: opened.append(kw["view"]),
        },
    )()
    monkeypatch.setattr(slackd, "store", FakeStore)
    cfg = type(
        "Cfg",
        (),
        {
            "slack_bot_token": "xoxb-x",
            "slack_app_token": "xapp-x",
            "slack_signing_secret": "",
            "slack_channel": "C1",
            "database_url": "postgresql://x/y",
            "approver_ids": frozenset({"U1"}),
            "trip_transport": "11",
            "require_slack": lambda self: None,
        },
    )()
    slackd.build_app(cfg)

    def submit(user="U1", trigger="T-1", **typed):
        acks = []
        body = {"user": {"id": user}, "trigger_id": trigger}
        app.handlers[TRIP_CALLBACK](
            ack=lambda **kw: acks.append(kw),
            body=body,
            view={"state": {"values": modal_state(**typed)}},
            client=client,
        )
        return acks

    def press(user="U1"):
        body = {"user": {"id": user}, "trigger_id": "T-0", "channel": {"id": "C1"}}
        app.handlers[ADD_TRIP](ack=lambda: None, body=body, client=client)

    return SimpleNamespace(submit=submit, press=press, recorded=recorded, said=said, opened=opened)


def test_a_trip_typed_in_slack_is_recorded_once(slack):
    assert slack.submit() == [{}]
    assert slack.submit() == [{}], "a redelivered submission is acked and ignored"
    (trip,) = slack.recorded
    assert (trip["day"], trip["km"], trip["actor"]) == (SEP_3, Decimal("42.5"), "U1")
    assert "Trip 1 recorded by <@U1>: Thu 03-09-2026, 42,50 km, Office → Venue" in slack.said[0]


def test_a_trip_that_does_not_add_up_is_sent_back_and_not_recorded(slack):
    (ack,) = slack.submit(km="0", purpose="")
    assert ack["response_action"] == "errors"
    assert set(ack["errors"]) == {"km", "purpose"}
    assert slack.recorded == []


def test_only_an_approver_can_add_a_trip(slack):
    (ack,) = slack.submit(user="U2")
    assert ack["response_action"] == "errors" and slack.recorded == []
    slack.press(user="U2")
    assert slack.opened == [] and slack.said == ["You are not on the approver list."]
    slack.press()
    assert slack.opened[0]["callback_id"] == TRIP_CALLBACK


@pytest.fixture
def conn():
    assert "test" in DSN, "this test drops tables; point it at a throwaway database"
    with store.connect(DSN) as c:
        with c.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS trip, claim_day, submission, slack_interaction")
        c.commit()
        store.ensure_schema(c)
        yield c


@pytest.fixture
def cfg():
    return Config(
        database_url=DSN,
        insite_host="portal.example.invalid",
        op_item="item",
        op_vault="vault",
        slack_bot_token="",
        slack_app_token="",
        slack_channel="",
        approver_ids=frozenset(),
        dry_run=False,
        profile_dir="/tmp/profile",
        booking_organisers=(),
        booking_prefixes=(),
        leave_prefixes=(),
        commute_page="/forms/woon-werk",
        home_page="/forms/thuiswerk",
        claims_page="/claims",
        trips_enabled=True,
        trip_page="/trip-form",
        trip_transport="11",
    )


class Portal:
    """The claim list and the forms. A trip lands with the manager the moment it is sent."""

    def __init__(self, monkeypatch, lines=(), lands=True):
        self.lines = list(lines)
        self.lands = lands
        self.rehearsed: list[date] = []
        self.sent: list[date] = []
        self.rows: list[date] = []
        self.cards: list[dict] = []
        self.alerts: list[str] = []
        self.sessions = 0

        @contextmanager
        def session(host, **kw):
            self.sessions += 1
            yield (object(), object())

        def fill_trip(page, url, line, *, dry_run=True):
            assert url == "https://portal.example.invalid/trip-form"
            (self.rehearsed if dry_run else self.sent).append(line.day)
            if not dry_run and self.lands:
                self.lines.append(
                    FiledLine(line.day, "Leidinggevende", ClaimType.TRIP, line.quantity)
                )
            return "38,2"

        def fill_rows(cfg, page, path, days):
            self.rows = list(days)

        def create(page, *, dry_run):
            if not dry_run:
                self.lines += [FiledLine(d, "Medewerker", ClaimType.COMMUTE) for d in self.rows]
            return not dry_run

        def insturen(page, dry_run):
            self.lines = [
                dataclasses.replace(ln, status="Leidinggevende")
                if ln.status == "Medewerker"
                else ln
                for ln in self.lines
            ]
            return True

        def card(cfg, conn, year, period, trips, **kw):
            self.cards.append({"period": (year, period), "ids": [t["id"] for t in trips], **kw})

        monkeypatch.setattr(cli, "open_session", session)
        monkeypatch.setattr(cli, "read_lines", lambda *a, **kw: list(self.lines))
        monkeypatch.setattr(cli, "fill_trip", fill_trip)
        monkeypatch.setattr(cli, "_fill_rows", fill_rows)
        monkeypatch.setattr(cli, "create_draft", create)
        monkeypatch.setattr(cli, "open_task_for", lambda *a, **kw: None)
        monkeypatch.setattr(cli, "submit_declaration", insturen)
        monkeypatch.setattr(cli, "alert", lambda cfg, text: self.alerts.append(text) or True)
        monkeypatch.setattr(cli, "notify", lambda cfg, text: True)
        monkeypatch.setattr(cli, "_post_card", lambda *a, **kw: None)
        monkeypatch.setattr(cli, "_post_trip_card", card)


def trip(conn, day, km="42.50", purpose="Team day") -> int:
    return store.add_trip(
        conn,
        day,
        Decimal(km),
        transport="11",
        origin="Office",
        destination="Venue",
        purpose=purpose,
        actor="test",
    )


def states(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT state FROM trip ORDER BY day, id")
        return [r["state"] for r in cur.fetchall()]


def build(cfg, period="2026-09"):
    return cli.cmd_build(cfg, argparse.Namespace(period=period))


def submit(cfg):
    return cli.cmd_submit(cfg, argparse.Namespace(year=None, period=None))


def approve(conn, claim_type=ClaimType.TRIP, digest=None):
    digest = digest or store.get_submission(conn, 2026, 9, claim_type)["lines_digest"]
    return store.approve_submission(conn, 2026, 9, claim_type, digest, "U1")


@pytest.fixture
def run(monkeypatch):
    """The CLI as typed, against the test database."""
    monkeypatch.delenv("DRY_RUN", raising=False)
    for name, value in {
        "DATABASE_URL": DSN,
        "INSITE_HOST": "portal.example.invalid",
        "COMMUTE_PAGE_PATH": "/forms/woon-werk",
        "HOME_PAGE_PATH": "/forms/thuiswerk",
        "TRIP_TRANSPORT": "11",
    }.items():
        monkeypatch.setenv(name, value)
    return lambda *argv: cli.main(["trip", *argv])


@pg
def test_a_trip_on_an_office_day_goes_in_beside_the_commute(conn, cfg, monkeypatch, run, capsys):
    """The extra kilometres on top of a commute: two claims, neither in the other's way."""
    store.record_day(conn, DayClassification(SEP_3, Verdict.OFFICE, [Reason.BOOKING_PRESENT]))
    assert run("add", "2026-09-03", "42,5", "--purpose", "Team day", "--from", "Office",
               "--to", "Venue 1, 1234 AB Town") == 0  # fmt: skip
    assert "claims a commute too" in capsys.readouterr().out
    portal = Portal(monkeypatch)

    assert build(cfg) == 0
    assert portal.rehearsed == [SEP_3] and portal.sent == [], "build never sends a trip"
    assert portal.cards[0]["routes"] == {1: "38,2"}
    sub = store.get_submission(conn, 2026, 9, ClaimType.TRIP)
    assert (sub["state"], sub["line_count"]) == ("awaiting_approval", 1)
    assert store.trips_between(conn, SEP_3, SEP_3)[0]["submission_id"] == sub["id"]

    assert approve(conn) == (True, "approved 1 trip(s)")
    assert approve(conn, ClaimType.COMMUTE)[0]
    assert submit(cfg) == 0

    assert portal.alerts == []
    assert portal.sent == [SEP_3]
    assert states(conn) == ["submitted"]
    assert store.get_submission(conn, 2026, 9, ClaimType.TRIP)["state"] == "submitted"
    assert store.get_submission(conn, 2026, 9, ClaimType.COMMUTE)["state"] == "submitted"

    sessions = portal.sessions
    assert build(cfg) == 0 and submit(cfg) == 0
    assert portal.sessions == sessions, "nothing left, so nothing signs in"


@pg
def test_two_trips_on_one_day_are_two_claims(conn, cfg, monkeypatch):
    trip(conn, SEP_3, "42.50")
    trip(conn, SEP_3, "8.00", purpose="Back")
    portal = Portal(monkeypatch)

    assert build(cfg) == 0
    assert approve(conn)[0]
    assert submit(cfg) == 0
    assert portal.sent == [SEP_3, SEP_3]
    assert states(conn) == ["submitted", "submitted"]
    assert portal.alerts == []


@pg
def test_a_trip_is_claimed_only_once_its_date_has_passed(conn, cfg, monkeypatch, run):
    ahead = date.today() + timedelta(days=40)
    assert run("add", ahead.isoformat(), "12", "--purpose", "Visit", "--from", "A",
               "--to", "B") == 0  # fmt: skip
    year, period = ahead.year, ahead.month
    assert store.claimable_trips(conn, year, period) == []
    assert store.open_trip_periods(conn, year, period) == []
    portal = Portal(monkeypatch)
    assert build(cfg, f"{year}-{period:02d}") == 0
    assert portal.sessions == 0


@pg
def test_a_changed_trip_voids_its_approval(conn, cfg, monkeypatch, run):
    first = trip(conn, SEP_3)
    portal = Portal(monkeypatch)
    assert build(cfg) == 0
    card = store.get_submission(conn, 2026, 9, ClaimType.TRIP)["lines_digest"]

    trip(conn, SEP_7, "10.00")
    ok, message = approve(conn, digest=card)
    assert not ok and "changed since this card was posted" in message

    assert run("remove", "2") == 0
    assert approve(conn, digest=card)[0], "back to exactly what the card showed"

    assert run("remove", str(first)) == 0
    assert submit(cfg) == 1
    assert portal.sent == []
    assert "changed after the approval" in portal.alerts[0]
    assert store.get_submission(conn, 2026, 9, ClaimType.TRIP)["state"] == "awaiting_approval"


@pg
def test_a_commute_approval_cannot_approve_trips(conn, cfg, monkeypatch):
    trip(conn, SEP_3)
    Portal(monkeypatch)
    assert build(cfg) == 0
    digest = store.get_submission(conn, 2026, 9, ClaimType.TRIP)["lines_digest"]
    assert not approve(conn, ClaimType.COMMUTE, digest)[0]
    assert store.get_submission(conn, 2026, 9, ClaimType.TRIP)["state"] == "awaiting_approval"


@pg
def test_a_trip_already_in_afas_is_not_sent_again(conn, cfg, monkeypatch):
    """Filed by hand: AFAS outranks the ledger, and it is marked filed instead."""
    trip(conn, SEP_3)
    portal = Portal(monkeypatch, [FiledLine(SEP_3, "Akkoord", ClaimType.TRIP, "42,50")])
    assert build(cfg) == 0
    assert states(conn) == ["submitted"]
    assert portal.rehearsed == [] and portal.cards == []


@pg
def test_a_trip_afas_holds_with_other_kilometres_goes_to_a_human(conn, cfg, monkeypatch):
    trip(conn, SEP_3)
    portal = Portal(monkeypatch, [FiledLine(SEP_3, "Akkoord", ClaimType.TRIP, "40,00")])
    assert build(cfg) == 1
    assert states(conn) == ["needs_input"]
    assert "other trip lines on 03-09-2026" in portal.alerts[0]
    assert portal.cards == []


@pg
def test_trips_off_means_build_leaves_them_alone(conn, cfg, monkeypatch):
    trip(conn, SEP_3)
    portal = Portal(monkeypatch)
    assert build(dataclasses.replace(cfg, trips_enabled=False)) == 0
    assert portal.sessions == 0 and portal.cards == []
    assert states(conn) == ["confirmed"]


@pg
def test_trips_on_without_their_form_refuse_to_build(conn, cfg, monkeypatch):
    trip(conn, SEP_3)
    portal = Portal(monkeypatch)
    assert build(dataclasses.replace(cfg, trip_page="")) == 2
    assert "TRIP_PAGE_PATH is not set" in portal.alerts[0]
    assert portal.sessions == 0
    assert store.get_submission(conn, 2026, 9, ClaimType.TRIP) is None


@pg
def test_a_dry_run_rehearses_trips_and_its_card_cannot_be_approved(conn, cfg, monkeypatch):
    trip(conn, SEP_3)
    portal = Portal(monkeypatch)
    dry = dataclasses.replace(cfg, dry_run=True)
    assert build(dry) == 0
    assert portal.rehearsed == [SEP_3]
    assert store.get_submission(conn, 2026, 9, ClaimType.TRIP)["state"] == "drafted"
    assert not approve(conn)[0]
    assert build(dry) == 0 and portal.rehearsed == [SEP_3], "rehearsed once, not every day"
    assert submit(dry) == 0 and portal.sent == []


@pg
def test_a_send_that_died_midway_settles_from_afas_and_never_sends_again(conn, cfg, monkeypatch):
    trip(conn, SEP_3)
    trip(conn, SEP_7, "10.00")
    portal = Portal(monkeypatch)
    assert build(cfg) == 0
    assert approve(conn)[0]
    store.set_submission_state(conn, 2026, 9, ClaimType.TRIP, "in_flight")
    portal.lines = [FiledLine(SEP_3, "Leidinggevende", ClaimType.TRIP, "42,50")]

    assert submit(cfg) == 1
    assert portal.sent == []
    assert states(conn) == ["submitted", "confirmed"]
    assert store.get_submission(conn, 2026, 9, ClaimType.TRIP)["state"] == "failed"
    assert "1 of 2 trip(s)" in portal.alerts[0]

    # What is left goes on a card of its own: same month, same round.
    assert build(cfg) == 0
    assert portal.cards[-1]["ids"] == [2]


@pg
def test_a_send_afas_does_not_confirm_is_not_a_filing(conn, cfg, monkeypatch):
    trip(conn, SEP_3)
    portal = Portal(monkeypatch, lands=False)
    assert build(cfg) == 0
    assert approve(conn)[0]
    assert submit(cfg) == 1
    assert portal.sent == [SEP_3]
    assert states(conn) == ["confirmed"]
    sub = store.get_submission(conn, 2026, 9, ClaimType.TRIP)
    assert sub["state"] == "needs_reconciliation"


@pg
def test_submit_holds_trips_while_they_are_switched_off(conn, cfg, monkeypatch):
    trip(conn, SEP_3)
    portal = Portal(monkeypatch)
    assert build(cfg) == 0
    assert approve(conn)[0]
    off = dataclasses.replace(cfg, trips_enabled=False)
    assert submit(off) == 0 and submit(off) == 0
    assert portal.sent == [] and portal.sessions == 1, "only the build signed in"
    assert len(portal.alerts) == 1 and "1 trip declaration(s) wait" in portal.alerts[0]
    assert store.get_submission(conn, 2026, 9, ClaimType.TRIP)["state"] == "approved"


@pg
def test_a_trip_afas_holds_cannot_be_removed(conn, cfg, monkeypatch, run):
    trip(conn, SEP_3)
    Portal(monkeypatch, [FiledLine(SEP_3, "Akkoord", ClaimType.TRIP, "42,50")])
    assert build(cfg) == 0
    assert run("remove", "1") == 1
    assert run("remove", "99") == 1
    assert states(conn) == ["submitted"]


@pg
@pytest.mark.parametrize(
    "argv",
    [
        ["2026-09-03", "0"],
        ["2026-09-03", "-4"],
        ["2026-09-03", "4.125"],
        ["2026-09-03", "abc"],
        ["2026-09-31", "4"],
        ["2026-09-03", "4", "--transport", "99"],
        ["2026-09-03", "4", "--purpose", "x" * 101],
        ["2026-09-03", "4", "--purpose", "  "],
    ],
)
def test_a_trip_that_does_not_add_up_is_refused_and_records_nothing(conn, run, argv):
    base = {"--purpose": "Team day", "--from": "Office", "--to": "Venue"}
    flags = dict(zip(argv[2::2], argv[3::2], strict=True))
    extra = [x for flag, value in (base | flags).items() for x in (flag, value)]
    assert run("add", *argv[:2], *extra) == 2
    assert store.trips_between(conn, date.min, date.max) == []


@pg
def test_trips_are_listed_with_where_they_stand(conn, run, capsys):
    trip(conn, SEP_3, purpose="Team day")
    assert run("list", "--period", "2026-09") == 0
    out = capsys.readouterr().out
    assert "Thu 03-09-2026" in out and "42,50 km" in out and "confirmed" in out
    assert run("list", "--period", "2026-10") == 0
    assert capsys.readouterr().out.strip() == "no trips recorded"

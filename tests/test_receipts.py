"""Parking receipts: parsing, the card, the modal and matching against the claim list."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from afas_declaraties import store
from afas_declaraties.models import ClaimType, parse_receipt
from afas_declaraties.readback import FiledLine, receipt_position
from afas_declaraties.slack_blocks import (
    RECEIPT_CALLBACK,
    parse_decision_value,
    read_receipt_modal,
    receipt_card,
    receipt_modal,
)

DEC_17 = date(2026, 12, 17)


def _receipt(**over) -> dict:
    return {
        "id": 1,
        "day": DEC_17,
        "amount": Decimal("5.00"),
        "note": "Parking",
        "file_name": "receipt.jpeg",
        "file_sha256": "a" * 64,
    } | over


def test_a_receipt_parses_dutch_amounts():
    receipt, problems = parse_receipt("2026-12-17", "5,00", " Parking ")
    assert problems == {}
    assert receipt == {"day": DEC_17, "amount": Decimal("5.00"), "note": "Parking"}


def test_a_receipt_refuses_what_it_cannot_file():
    future = (date.today() + timedelta(days=1)).isoformat()
    _, problems = parse_receipt(future, "5.001", "")
    assert set(problems) == {"day", "amount", "note"}
    assert set(parse_receipt("17-12-2026", "0", "x")[1]) == {"day", "amount"}


def test_a_changed_photo_voids_the_approval():
    one = store.receipts_digest([_receipt()])
    assert one == store.receipts_digest([_receipt()])
    assert one != store.receipts_digest([_receipt(file_sha256="b" * 64)])
    assert one != store.receipts_digest([_receipt(amount=Decimal("5.01"))])


def _line(day: date, status: str = "Leidinggevende", kind=ClaimType.PARKING) -> FiledLine:
    return FiledLine(day, status, kind)


def test_receipts_match_parking_lines_by_date_and_count():
    other = DEC_17 + timedelta(days=1)
    pos = receipt_position([_line(DEC_17)], [DEC_17, other])
    assert (pos.filed, pos.absent, pos.conflict) == ([DEC_17], [other], [])


def test_anything_unclear_on_the_date_is_a_conflict():
    assert receipt_position([_line(DEC_17, "Afgewezen")], [DEC_17]).conflict == [DEC_17]
    assert receipt_position([_line(DEC_17), _line(DEC_17)], [DEC_17]).conflict == [DEC_17]


def test_other_claim_types_do_not_count_and_settled_lines_are_taken_off():
    assert receipt_position([_line(DEC_17, kind=ClaimType.TRIP)], [DEC_17]).absent == [DEC_17]
    pos = receipt_position([_line(DEC_17), _line(DEC_17)], [DEC_17], settled=[DEC_17])
    assert pos.filed == [DEC_17]


def test_the_live_card_carries_the_parking_decision():
    blocks = receipt_card(year=2026, period=12, receipts=[_receipt()], digest="d1", dry_run=False)
    actions = next(b for b in blocks if b["type"] == "actions")
    year, period, kind, digest = parse_decision_value(actions["elements"][0]["value"])
    assert (year, period, kind, digest) == (2026, 12, ClaimType.PARKING, "d1")
    assert "€ 5,00" in str(blocks)


def test_a_dry_card_has_no_buttons():
    blocks = receipt_card(year=2026, period=12, receipts=[_receipt()], digest="d", dry_run=True)
    assert not [b for b in blocks if b["type"] == "actions"]


def test_the_modal_reads_back_its_fields_and_file():
    modal = receipt_modal()
    assert modal["callback_id"] == RECEIPT_CALLBACK
    assert {b["block_id"] for b in modal["blocks"]} == {"day", "amount", "note", "file"}
    values = {
        "day": {"value": {"selected_date": "2026-12-17"}},
        "amount": {"value": {"value": "5,00"}},
        "note": {"value": {"value": "Parking"}},
        "file": {"value": {"files": [{"id": "F1", "name": "r.jpg"}]}},
    }
    typed = read_receipt_modal(values)
    assert typed == {
        "day": "2026-12-17",
        "amount": "5,00",
        "note": "Parking",
        "file": {"id": "F1", "name": "r.jpg"},
    }


# --- The ledger, build, approval and submit, against Postgres --------------------

import argparse  # noqa: E402
import dataclasses  # noqa: E402
import os  # noqa: E402
from contextlib import contextmanager  # noqa: E402

import pytest  # noqa: E402

from afas_declaraties import cli  # noqa: E402
from afas_declaraties.config import Config  # noqa: E402

DSN = os.environ.get("TEST_DATABASE_URL", "")
pg = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL is not set")
DEC_18 = DEC_17 + timedelta(days=1)


@pytest.fixture
def conn():
    assert "test" in DSN, "this test drops tables; point it at a throwaway database"
    with store.connect(DSN) as c:
        with c.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS receipt, claim_day, submission, trip")
        c.commit()
        store.ensure_schema(c)
        yield c
        # Filed receipts count as filed days, which other suites' claim lists lack.
        c.rollback()
        with c.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS receipt")
        c.commit()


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
        parking_form="Parking",
    )


class Portal:
    """The claim list and the parking form. A receipt lands the moment it is sent."""

    def __init__(self, monkeypatch, lines=(), lands=True):
        self.lines = list(lines)
        self.lands = lands
        self.rehearsed: list[date] = []
        self.sent: list[tuple[date, str, bytes]] = []
        self.alerts: list[str] = []

        @contextmanager
        def session(host, **kw):
            yield (object(), object())

        def fill_receipt(page, url, line, *, dry_run=True):
            assert url == "https://portal.example.invalid/parking-form"
            if dry_run:
                self.rehearsed.append(line.day)
                return
            self.sent.append((line.day, line.quantity, line.file_data))
            if self.lands:
                self.lines.append(FiledLine(line.day, "Leidinggevende", ClaimType.PARKING))

        monkeypatch.setattr(cli, "open_session", session)
        monkeypatch.setattr(cli, "read_lines", lambda *a, **kw: list(self.lines))
        monkeypatch.setattr(cli, "fill_receipt", fill_receipt)
        monkeypatch.setattr(
            cli, "_receipt_url", lambda cfg, page: "https://portal.example.invalid/parking-form"
        )
        monkeypatch.setattr(cli, "alert", lambda cfg, text: self.alerts.append(text) or True)
        monkeypatch.setattr(cli, "notify", lambda cfg, text: True)


def receipt(conn, day=DEC_17, amount="5.00", photo=b"jpeg") -> int:
    return store.add_receipt(
        conn,
        day,
        Decimal(amount),
        note="P+R",
        file_name="r.jpeg",
        file_data=photo,
        actor="test",
    )


def states(conn) -> list[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT state FROM receipt ORDER BY day, id")
        return [r["state"] for r in cur.fetchall()]


def build(cfg):
    return cli.cmd_build(cfg, argparse.Namespace(period="2026-12"))


def submit(cfg):
    return cli.cmd_submit(cfg, argparse.Namespace(year=None, period=None))


def approve(conn, digest=None):
    digest = digest or store.get_submission(conn, 2026, 12, ClaimType.PARKING)["lines_digest"]
    return store.approve_submission(conn, 2026, 12, ClaimType.PARKING, digest, "U1")


@pg
def test_a_receipt_is_rehearsed_approved_and_filed_with_its_photo(conn, cfg, monkeypatch):
    receipt(conn)
    portal = Portal(monkeypatch)
    assert build(cfg) == 0
    assert portal.rehearsed == [DEC_17] and portal.sent == []
    assert store.get_submission(conn, 2026, 12, ClaimType.PARKING)["state"] == "awaiting_approval"
    assert approve(conn)[0]
    assert submit(cfg) == 0
    assert portal.sent == [(DEC_17, "5,00", b"jpeg")]
    assert states(conn) == ["submitted"]
    assert store.get_submission(conn, 2026, 12, ClaimType.PARKING)["state"] == "submitted"
    assert DEC_17 in store.submitted_days(conn)


@pg
def test_a_receipt_changed_after_approval_is_not_sent(conn, cfg, monkeypatch):
    first = receipt(conn)
    portal = Portal(monkeypatch)
    assert build(cfg) == 0
    card = store.get_submission(conn, 2026, 12, ClaimType.PARKING)["lines_digest"]
    assert approve(conn, card)[0]
    store.remove_receipt(conn, first)
    receipt(conn, photo=b"another photo")
    assert submit(cfg) == 1
    assert portal.sent == []
    assert "changed after the approval" in portal.alerts[0]


@pg
def test_a_receipt_already_in_afas_is_not_sent_again(conn, cfg, monkeypatch):
    receipt(conn)
    portal = Portal(monkeypatch, [FiledLine(DEC_17, "Akkoord", ClaimType.PARKING)])
    assert build(cfg) == 0
    assert states(conn) == ["submitted"] and portal.rehearsed == []


@pg
def test_receipts_off_means_build_and_submit_leave_them_alone(conn, cfg, monkeypatch):
    receipt(conn)
    portal = Portal(monkeypatch)
    off = dataclasses.replace(cfg, parking_form="")
    assert build(off) == 0 and portal.rehearsed == []
    assert build(cfg) == 0 and approve(conn)[0]
    assert submit(off) == 0
    assert portal.sent == [] and "PARKING_FORM is not set" in portal.alerts[0]


@pg
def test_a_send_that_died_midway_settles_from_afas(conn, cfg, monkeypatch):
    receipt(conn)
    receipt(conn, DEC_18, "7.50")
    portal = Portal(monkeypatch)
    assert build(cfg) == 0 and approve(conn)[0]
    store.set_submission_state(conn, 2026, 12, ClaimType.PARKING, "in_flight")
    portal.lines = [FiledLine(DEC_17, "Leidinggevende", ClaimType.PARKING)]
    assert submit(cfg) == 1
    assert portal.sent == []
    assert states(conn) == ["submitted", "confirmed"]
    assert "1 of 2 receipt(s)" in portal.alerts[0]


def test_a_photo_is_fetched_only_from_slack():
    from afas_declaraties.slackd import fetch_slack_file

    with pytest.raises(ValueError, match="files.slack.com"):
        fetch_slack_file("xoxb-x", {"url_private_download": "https://example.invalid/r.jpg"})
    with pytest.raises(ValueError, match="files.slack.com"):
        fetch_slack_file("xoxb-x", {})

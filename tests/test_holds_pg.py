"""The holds ledger on a real Postgres: what the bot made is all it may ever remove.

Skipped without TEST_DATABASE_URL.
"""

from __future__ import annotations

import os
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from afas_declaraties import store
from afas_declaraties.holds import Hold

DSN = os.environ.get("TEST_DATABASE_URL", "")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL is not set")

AMS = ZoneInfo("Europe/Amsterdam")
MON = date(2026, 12, 7)


def at(h: int) -> datetime:
    return datetime.combine(MON, time(h), AMS)


@pytest.fixture
def conn():
    assert "test" in DSN, "this test drops tables; point it at a throwaway database"
    with store.connect(DSN) as c:
        with c.cursor() as cur:
            cur.execute("DROP TABLE IF EXISTS work_hold")
        c.commit()
        store.ensure_schema(c)
        yield c


def test_a_hold_is_unconfirmed_until_confirmed_then_forgotten(conn):
    held = Hold(at(9), at(10), "Busy")
    store.remember_hold(conn, held)
    store.remember_hold(conn, held)
    [row] = store.holds_between(conn, at(0), at(23))
    assert (row["starts_at"], row["ends_at"], row["subject"]) == (held.start, held.end, "Busy")
    assert row["confirmed_at"] is None

    store.confirm_hold(conn, held)
    assert store.holds_between(conn, at(0), at(23))[0]["confirmed_at"] is not None
    assert store.forget_unconfirmed_holds(conn) == 0

    store.forget_hold(conn, held)
    assert store.holds_between(conn, at(0), at(23)) == []


def test_a_hand_made_event_is_recorded_confirmed_and_survives_the_reset(conn):
    store.remember_hold(conn, Hold(at(9), at(10), "Busy"), by_hand=True)
    [row] = store.holds_between(conn, at(0), at(23))
    assert row["by_hand"] is True and row["confirmed_at"] is not None
    assert store.forget_unconfirmed_holds(conn) == 0


def test_only_holds_still_running_in_the_window_come_back(conn):
    for h in (8, 12, 16):
        store.remember_hold(conn, Hold(at(h), at(h + 1), "Busy"))
    assert [r["starts_at"] for r in store.holds_between(conn, at(9), at(16))] == [at(12)]

    store.forget_holds_before(conn, at(13))
    assert [r["starts_at"] for r in store.holds_between(conn, at(0), at(23))] == [at(16)]
    assert store.forget_unconfirmed_holds(conn) == 1

"""The claim ledger, on the shared CNPG Postgres.

This is the system of record, not AFAS. AFAS is an output format: a portal
change, a rejected line or a lost session must never lose the knowledge of what
was worked where. Raw SQL with idempotent DDL, matching the house pattern in
github-timesheet -- no ORM, no migration tool.

The central invariant is structural rather than procedural: ``claim_day`` is
keyed by date, so a single day physically cannot hold both a commute and a
working-from-home claim. Art. 31a lid 12 Wet LB 1964 makes those two mutually
exclusive per day, and an invariant that matters this much should be enforced
by the database rather than by remembering to check.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import date
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from .models import ClaimType, DayClassification, DayState, Verdict

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS claim_day (
    day             date PRIMARY KEY,
    claim_type      text,
    state           text        NOT NULL,
    verdict         text        NOT NULL,
    reasons         text[]      NOT NULL DEFAULT '{}',
    evidence        jsonb       NOT NULL DEFAULT '{}'::jsonb,
    period_year     integer,
    period_no       integer,
    overridden_by   text,
    overridden_at   timestamptz,
    first_seen_at   timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT claim_type_valid
        CHECK (claim_type IS NULL OR claim_type IN ('commute', 'home')),
    -- A day that will be claimed must say what it is claiming. A day that will
    -- not be claimed must not carry a claim type it could later be read as.
    CONSTRAINT state_matches_claim_type CHECK (
        (state IN ('planned','confirmed','drafted','submitted') AND claim_type IS NOT NULL)
     OR (state IN ('needs_input','excluded','failed'))
    )
);

CREATE INDEX IF NOT EXISTS claim_day_period_idx ON claim_day (period_year, period_no);
CREATE INDEX IF NOT EXISTS claim_day_state_idx  ON claim_day (state);

CREATE TABLE IF NOT EXISTS submission (
    id            bigserial PRIMARY KEY,
    period_year   integer NOT NULL,
    period_no     integer NOT NULL,
    claim_type    text    NOT NULL,
    -- 1 is the month's declaration. Days that turn up after it is filed go in
    -- a top-up, the next round, which is a declaration of its own in AFAS.
    round_no      integer NOT NULL DEFAULT 1,
    lines_digest  text    NOT NULL,
    line_count    integer NOT NULL,
    state         text    NOT NULL,
    approved_by   text,
    approved_at   timestamptz,
    insite_ref    text,
    last_error    text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT one_submission_per_round UNIQUE (period_year, period_no, claim_type, round_no),
    CONSTRAINT submission_state_valid CHECK (
        state IN ('drafted','awaiting_approval','approved','in_flight',
                  'submitted','rejected','failed','needs_reconciliation')
    )
);

-- A table from before top-ups held one declaration per period and type. Guarded
-- because an ALTER waits for every open transaction on the table, and every job
-- runs this first.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'submission'::regclass
                     AND conname = 'one_submission_per_round') THEN
        PERFORM set_config('lock_timeout', '10s', true);
        ALTER TABLE submission ADD COLUMN IF NOT EXISTS round_no integer NOT NULL DEFAULT 1;
        ALTER TABLE submission DROP CONSTRAINT IF EXISTS one_submission_per_period;
        ALTER TABLE submission ADD CONSTRAINT one_submission_per_round
            UNIQUE (period_year, period_no, claim_type, round_no);
    END IF;
END $$;

-- Socket Mode redelivers on reconnect, so every handler must be able to
-- recognise a replay. Without this a reconnect during an approval could submit
-- the same declaration twice.
CREATE TABLE IF NOT EXISTS slack_interaction (
    dedupe_key  text PRIMARY KEY,
    kind        text NOT NULL,
    actor       text,
    handled_at  timestamptz NOT NULL DEFAULT now()
);

-- Yearly documents fetched from InSite and handed on, so one is fetched once.
CREATE TABLE IF NOT EXISTS fetched_document (
    kind        text        NOT NULL,
    year        integer     NOT NULL,
    sha256      text        NOT NULL,
    fetched_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, year)
);

-- Business trips, claimed by the kilometre. Not keyed by date: a trip is the
-- kilometres on top of whatever the day claims, never a second commute, and
-- several can share a date. Each one is a declaration of its own in AFAS.
CREATE TABLE IF NOT EXISTS trip (
    id             bigserial PRIMARY KEY,
    day            date          NOT NULL,
    km             numeric(8,2)  NOT NULL,
    transport      text          NOT NULL,
    origin         text          NOT NULL,
    destination    text          NOT NULL,
    purpose        text          NOT NULL,
    state          text          NOT NULL DEFAULT 'confirmed',
    period_year    integer       NOT NULL,
    period_no      integer       NOT NULL,
    -- The card, and so the approval, it went out on.
    submission_id  bigint,
    recorded_by    text,
    created_at     timestamptz   NOT NULL DEFAULT now(),
    updated_at     timestamptz   NOT NULL DEFAULT now(),
    CONSTRAINT trip_km_positive CHECK (km > 0),
    CONSTRAINT trip_state_valid
        CHECK (state IN ('confirmed', 'needs_input', 'excluded', 'submitted'))
);

CREATE INDEX IF NOT EXISTS trip_period_idx ON trip (period_year, period_no);

-- Parking receipts. Like a trip, each one is a declaration of its own in AFAS,
-- and the photo goes with it, so it is kept here until AFAS holds the claim.
CREATE TABLE IF NOT EXISTS receipt (
    id             bigserial PRIMARY KEY,
    day            date          NOT NULL,
    amount         numeric(8,2)  NOT NULL,
    note           text          NOT NULL,
    file_name      text          NOT NULL,
    file_data      bytea         NOT NULL,
    file_sha256    text          NOT NULL,
    state          text          NOT NULL DEFAULT 'confirmed',
    period_year    integer       NOT NULL,
    period_no      integer       NOT NULL,
    submission_id  bigint,
    recorded_by    text,
    created_at     timestamptz   NOT NULL DEFAULT now(),
    updated_at     timestamptz   NOT NULL DEFAULT now(),
    CONSTRAINT receipt_amount_positive CHECK (amount > 0),
    CONSTRAINT receipt_state_valid
        CHECK (state IN ('confirmed', 'needs_input', 'excluded', 'submitted'))
);

CREATE INDEX IF NOT EXISTS receipt_period_idx ON receipt (period_year, period_no);

-- A month someone asked to claim before it is over. Written by Slack or the
-- CLI, taken by the ahead job, which plans and builds it. `started` is written
-- before anything signs in and is never picked up again on its own.
CREATE TABLE IF NOT EXISTS ahead_request (
    period_year   integer     NOT NULL,
    period_no     integer     NOT NULL,
    state         text        NOT NULL,
    requested_by  text,
    requested_at  timestamptz NOT NULL DEFAULT now(),
    note          text,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (period_year, period_no),
    CONSTRAINT ahead_state_valid CHECK (state IN ('pending', 'started', 'done', 'failed'))
);

-- Leave read from the calendar. A range is one vacation request, filed only once
-- it is approved in Slack, and `in_flight` is written before the click that files
-- it. A weekly series is put to Slack once as `posted` and filed by hand. A row is
-- never rewritten to other days: a changed calendar makes it `stale` and a new
-- row takes its place.
CREATE TABLE IF NOT EXISTS leave_request (
    id          bigserial   PRIMARY KEY,
    kind        text        NOT NULL,
    first_day   date        NOT NULL,
    last_day    date        NOT NULL,
    weekday     smallint,
    open_ended  boolean     NOT NULL DEFAULT false,
    hours       text        NOT NULL DEFAULT '',
    balance     text        NOT NULL DEFAULT '',
    state       text        NOT NULL,
    slack_ts    text,
    decided_by  text,
    decided_at  timestamptz,
    last_error  text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT leave_kind_valid CHECK (kind IN ('range', 'weekly')),
    CONSTRAINT leave_days_ordered CHECK (first_day <= last_day),
    CONSTRAINT leave_state_valid CHECK (state IN (
        'awaiting_approval', 'approved', 'in_flight', 'requested', 'booked',
        'rejected', 'stale', 'needs_reconciliation', 'posted'))
);
"""

#: Namespaced advisory-lock id. Browser jobs must not overlap: two concurrent
#: headless logins against one corporate account is how an account gets locked.
BROWSER_LOCK_ID = 0x_AFA5_DEC1


#: Seconds to wait before each new try when a connect fails. The path to the database
#: drops the odd new connection, and a job that dies on one misses its whole run.
CONNECT_RETRY_PAUSES = (5, 15)


@contextmanager
def connect(dsn: str) -> Iterator[psycopg.Connection]:
    for pause in (*CONNECT_RETRY_PAUSES, None):
        try:
            conn = psycopg.connect(dsn, row_factory=dict_row, autocommit=False)
            break
        except psycopg.OperationalError as exc:
            if pause is None:
                raise
            logger.warning("store: connect failed, retrying in %ss: %s", pause, exc)
            time.sleep(pause)
    with conn:
        yield conn


def ensure_schema(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(SCHEMA)
    conn.commit()
    logger.info("store: schema ensured")


@contextmanager
def browser_lock(conn: psycopg.Connection) -> Iterator[bool]:
    """Session-scoped advisory lock around any browser-driving work.

    Yields False rather than blocking, so a job that cannot get the lock exits
    cleanly instead of queueing behind one that may be stuck in an SSO flow.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_lock(%s) AS got", (BROWSER_LOCK_ID,))
        got = cur.fetchone()["got"]
    try:
        yield got
    finally:
        if got:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (BROWSER_LOCK_ID,))


def period_for(day: date) -> tuple[int, int]:
    """AFAS payroll period for a date.

    Calendar months, which matches the environment observed. Kept as one
    function so a 13-period calendar becomes a single change rather than a hunt
    through every caller.
    """
    return day.year, day.month


def period_end(year: int, period: int) -> date:
    return date(year, period, calendar.monthrange(year, period)[1])


def record_day(conn: psycopg.Connection, c: DayClassification) -> None:
    """Freeze one classified day.

    A day already submitted is never rewritten: the claim is filed and the
    ledger must keep saying what was filed, whatever the calendar says later.
    A human override is likewise not overwritten by a subsequent nightly run.
    """
    year, period = period_for(c.day)
    claim_type = c.claim_type.value if c.claim_type else None
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO claim_day (day, claim_type, state, verdict, reasons,
                                   evidence, period_year, period_no)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (day) DO UPDATE SET
                claim_type = EXCLUDED.claim_type,
                state      = EXCLUDED.state,
                verdict    = EXCLUDED.verdict,
                reasons    = EXCLUDED.reasons,
                evidence   = EXCLUDED.evidence,
                period_year= EXCLUDED.period_year,
                period_no  = EXCLUDED.period_no,
                updated_at = now()
            WHERE claim_day.state NOT IN ('submitted', 'drafted')
              AND claim_day.overridden_by IS NULL
            """,
            (
                c.day,
                claim_type,
                c.state.value,
                c.verdict.value,
                [r.value for r in c.reasons],
                json.dumps(c.evidence),
                year,
                period,
            ),
        )
    conn.commit()


#: What a human decision means as a verdict.
#:
#: The verdict is REPLACED, not left alone. A row reading
#: `verdict=office, claim_type=home` claims one thing and reads as another, and
#: the whole point of the ledger is to still make sense to someone reading it
#: three weeks later. That a person decided it is carried by the
#: `human_override` reason, which is what reason codes are for.
_OVERRIDE_VERDICT: dict[ClaimType | None, Verdict] = {
    ClaimType.COMMUTE: Verdict.OFFICE,
    ClaimType.HOME: Verdict.HOME,
    None: Verdict.ABSENT,
}


def apply_override(
    conn: psycopg.Connection, day: date, claim_type: ClaimType | None, actor: str
) -> bool:
    """Record a human decision for a day. Returns False if the day is already filed."""
    state = DayState.CONFIRMED.value if claim_type else DayState.EXCLUDED.value
    verdict = _OVERRIDE_VERDICT[claim_type].value
    year, period = period_for(day)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO claim_day (day, claim_type, state, verdict, reasons,
                                   evidence, period_year, period_no,
                                   overridden_by, overridden_at)
            VALUES (%s, %s, %s, %s, ARRAY['human_override'], '{}'::jsonb, %s, %s, %s, now())
            ON CONFLICT (day) DO UPDATE SET
                claim_type    = EXCLUDED.claim_type,
                state         = EXCLUDED.state,
                verdict       = EXCLUDED.verdict,
                reasons       = claim_day.reasons || ARRAY['human_override'],
                overridden_by = EXCLUDED.overridden_by,
                overridden_at = now(),
                updated_at    = now()
            WHERE claim_day.state <> 'submitted'
            RETURNING day
            """,
            (day, claim_type.value if claim_type else None, state, verdict, year, period, actor),
        )
        changed = cur.fetchone() is not None
    conn.commit()
    if not changed:
        logger.warning("store: refusing to override %s, already submitted", day)
    return changed


def claimable_days(
    conn: psycopg.Connection, year: int, period: int, claim_type: ClaimType
) -> list[dict]:
    """Days on the claim for a period. Excludes anything unresolved.

    `drafted` counts: a live `build` moves its days there, and approval and submit
    must still see them. Leaving it out voids the digest of every real draft.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT day, claim_type, state, reasons
            FROM claim_day
            WHERE period_year = %s AND period_no = %s
              AND claim_type = %s
              AND state IN ('planned', 'confirmed', 'drafted')
            ORDER BY day
            """,
            (year, period, claim_type.value),
        )
        return cur.fetchall()


def open_periods(conn: psycopg.Connection, year: int, period: int) -> list[tuple[int, int]]:
    """Periods up to the given one that still hold something to file or decide."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT period_year, period_no FROM claim_day
            WHERE (period_year, period_no) <= (%s, %s)
              AND state IN ('planned', 'confirmed', 'drafted', 'needs_input')
            ORDER BY period_year, period_no
            """,
            (year, period),
        )
        return [(r["period_year"], r["period_no"]) for r in cur.fetchall()]


def unresolved_days(conn: psycopg.Connection, year: int, period: int) -> list[dict]:
    """Days that need a human before the period can be considered complete."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT day, verdict, reasons FROM claim_day
            WHERE period_year = %s AND period_no = %s AND state = 'needs_input'
            ORDER BY day
            """,
            (year, period),
        )
        return cur.fetchall()


def lines_digest(lines: Sequence[date | str], claim_type: ClaimType) -> str:
    """Stable fingerprint of exactly what would be filed.

    A Slack approval is bound to this. If the set of days changes after the
    user approves, the digest moves and the approval is void -- so an approval
    can never be replayed against different content. A day is its ISO date,
    which sorts the same as the date does, so a day's digest never changed.
    """
    payload = claim_type.value + "|" + ",".join(sorted(str(line) for line in lines))
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def trips_digest(trips: Sequence[dict]) -> str:
    """The digest of every value a trip is filed with, so a changed trip voids its approval."""
    return lines_digest(
        [
            json.dumps(
                [
                    t["day"].isoformat(),
                    t["id"],
                    str(t["km"]),
                    t["transport"],
                    t["origin"],
                    t["destination"],
                    t["purpose"],
                ]
            )
            for t in trips
        ],
        ClaimType.TRIP,
    )


def receipts_digest(receipts: Sequence[dict]) -> str:
    """Every value a receipt is filed with, the photo included."""
    return lines_digest(
        [
            json.dumps(
                [r["day"].isoformat(), r["id"], str(r["amount"]), r["note"], r["file_sha256"]]
            )
            for r in receipts
        ],
        ClaimType.PARKING,
    )


_RECEIPT_COLUMNS = "id, day, amount, note, file_name, file_sha256, state, period_year, period_no"


def add_receipt(
    conn: psycopg.Connection,
    day: date,
    amount: Decimal,
    *,
    note: str,
    file_name: str,
    file_data: bytes,
    actor: str,
) -> int:
    year, period = period_for(day)
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO receipt (day, amount, note, file_name, file_data, file_sha256,
                                    period_year, period_no, recorded_by)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (
                day,
                amount,
                note,
                file_name,
                file_data,
                hashlib.sha256(file_data).hexdigest(),
                year,
                period,
                actor,
            ),
        )
        receipt_id = cur.fetchone()["id"]
    conn.commit()
    return receipt_id


def remove_receipt(conn: psycopg.Connection, receipt_id: int) -> bool:
    """Take a receipt off the claim. False if there is no such receipt or AFAS holds it."""
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE receipt SET state='excluded', updated_at=now()
               WHERE id = %s AND state <> 'submitted' RETURNING id""",
            (receipt_id,),
        )
        ok = cur.fetchone() is not None
    conn.commit()
    return ok


def receipts_between(conn: psycopg.Connection, start: date, end: date) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT {_RECEIPT_COLUMNS} FROM receipt WHERE day >= %s AND day <= %s "
            "ORDER BY day, id",
            (start, end),
        )
        return cur.fetchall()


def claimable_receipts(conn: psycopg.Connection, year: int, period: int) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            f"""SELECT {_RECEIPT_COLUMNS} FROM receipt
               WHERE period_year = %s AND period_no = %s AND state = 'confirmed'
               ORDER BY day, id""",
            (year, period),
        )
        return cur.fetchall()


def open_receipt_periods(conn: psycopg.Connection) -> list[tuple[int, int]]:
    """Every period that holds a receipt to claim. A receipt does not wait for month end."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT DISTINCT period_year, period_no FROM receipt WHERE state = 'confirmed'
               ORDER BY period_year, period_no"""
        )
        return [(r["period_year"], r["period_no"]) for r in cur.fetchall()]


def receipt_file(conn: psycopg.Connection, receipt_id: int) -> tuple[str, bytes]:
    with conn.cursor() as cur:
        cur.execute("SELECT file_name, file_data FROM receipt WHERE id = %s", (receipt_id,))
        row = cur.fetchone()
    return row["file_name"], bytes(row["file_data"])


def mark_receipts_state(conn: psycopg.Connection, ids: Sequence[int], state: DayState) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE receipt SET state=%s, updated_at=now()
               WHERE id = ANY(%s) AND state <> 'submitted'""",
            (state.value, list(ids)),
        )
    conn.commit()


def attach_receipts(conn: psycopg.Connection, ids: Sequence[int], year: int, period: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE receipt SET submission_id = s.id, updated_at = now()
               FROM (SELECT id FROM submission
                     WHERE period_year = %s AND period_no = %s AND claim_type = 'parking'
                     ORDER BY round_no DESC LIMIT 1) s
               WHERE receipt.id = ANY(%s)""",
            (year, period, list(ids)),
        )
    conn.commit()


def live_digest(
    conn: psycopg.Connection, year: int, period: int, claim_type: ClaimType
) -> tuple[str, int, str]:
    """What an approval for this period and type must still match: digest, count, noun."""
    if claim_type is ClaimType.TRIP:
        trips = claimable_trips(conn, year, period)
        return trips_digest(trips), len(trips), "trip"
    if claim_type is ClaimType.PARKING:
        receipts = claimable_receipts(conn, year, period)
        return receipts_digest(receipts), len(receipts), "receipt"
    days = [r["day"] for r in claimable_days(conn, year, period, claim_type)]
    return lines_digest(days, claim_type), len(days), "day"


def add_trip(
    conn: psycopg.Connection,
    day: date,
    km: Decimal,
    *,
    transport: str,
    origin: str,
    destination: str,
    purpose: str,
    actor: str,
) -> int:
    """Record a trip. A future date is fine: it is only claimed once it has passed."""
    year, period = period_for(day)
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO trip (day, km, transport, origin, destination, purpose,
                                 period_year, period_no, recorded_by)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (day, km, transport, origin, destination, purpose, year, period, actor),
        )
        trip_id = cur.fetchone()["id"]
    conn.commit()
    return trip_id


def remove_trip(conn: psycopg.Connection, trip_id: int) -> bool:
    """Take a trip off the claim. False if there is no such trip or AFAS holds it."""
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE trip SET state='excluded', updated_at=now()
               WHERE id = %s AND state <> 'submitted' RETURNING id""",
            (trip_id,),
        )
        ok = cur.fetchone() is not None
    conn.commit()
    return ok


def trips_between(conn: psycopg.Connection, start: date, end: date) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM trip WHERE day >= %s AND day <= %s ORDER BY day, id", (start, end)
        )
        return cur.fetchall()


def claimable_trips(conn: psycopg.Connection, year: int, period: int) -> list[dict]:
    """Trips on the claim for a period: recorded, not yet filed, and in the past."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT * FROM trip
               WHERE period_year = %s AND period_no = %s
                 AND state = 'confirmed' AND day < current_date
               ORDER BY day, id""",
            (year, period),
        )
        return cur.fetchall()


def open_trip_periods(conn: psycopg.Connection, year: int, period: int) -> list[tuple[int, int]]:
    """Periods up to the given one that still hold a trip to claim."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT DISTINCT period_year, period_no FROM trip
               WHERE (period_year, period_no) <= (%s, %s)
                 AND state = 'confirmed' AND day < current_date
               ORDER BY period_year, period_no""",
            (year, period),
        )
        return [(r["period_year"], r["period_no"]) for r in cur.fetchall()]


def mark_trips_state(conn: psycopg.Connection, ids: Sequence[int], state: DayState) -> None:
    """Advance a set of trips, without disturbing anything already submitted."""
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE trip SET state=%s, updated_at=now()
               WHERE id = ANY(%s) AND state <> 'submitted'""",
            (state.value, list(ids)),
        )
    conn.commit()


def attach_trips(conn: psycopg.Connection, ids: Sequence[int], year: int, period: int) -> None:
    """Note the declaration round, and so the approval, these trips went out on."""
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE trip SET submission_id = s.id, updated_at = now()
               FROM (SELECT id FROM submission
                     WHERE period_year = %s AND period_no = %s AND claim_type = 'trip'
                     ORDER BY round_no DESC LIMIT 1) s
               WHERE trip.id = ANY(%s)""",
            (year, period, list(ids)),
        )
    conn.commit()


def claim_slack_interaction(
    conn: psycopg.Connection, dedupe_key: str, kind: str, actor: str
) -> bool:
    """True if this interaction is new. False means Slack redelivered it."""
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO slack_interaction (dedupe_key, kind, actor)
               VALUES (%s, %s, %s) ON CONFLICT (dedupe_key) DO NOTHING
               RETURNING dedupe_key""",
            (dedupe_key, kind, actor),
        )
        fresh = cur.fetchone() is not None
    conn.commit()
    return fresh


def interaction_seen(conn: psycopg.Connection, dedupe_key: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM slack_interaction WHERE dedupe_key = %s", (dedupe_key,))
        return cur.fetchone() is not None


def open_round(conn: psycopg.Connection, year: int, period: int, claim_type: ClaimType) -> int:
    """The round a draft for this period belongs to: the latest, or a new one once it is filed."""
    row = get_submission(conn, year, period, claim_type)
    if row is None:
        return 1
    return row["round_no"] + 1 if row["state"] == "submitted" else row["round_no"]


def upsert_submission(
    conn: psycopg.Connection,
    year: int,
    period: int,
    claim_type: ClaimType,
    digest: str,
    line_count: int,
    state: str,
    *,
    error: str | None = None,
) -> None:
    """Record (or refresh) the declaration we intend to file for a period."""
    round_no = open_round(conn, year, period, claim_type)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO submission (period_year, period_no, claim_type, round_no,
                                    lines_digest, line_count, state, last_error)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (period_year, period_no, claim_type, round_no) DO UPDATE SET
                lines_digest = EXCLUDED.lines_digest,
                line_count   = EXCLUDED.line_count,
                state        = EXCLUDED.state,
                last_error   = EXCLUDED.last_error,
                updated_at   = now()
            -- A filed declaration is history. Never rewrite it, even if the
            -- classifier later changes its mind about one of the days.
            WHERE submission.state NOT IN ('submitted', 'in_flight')
            """,
            (year, period, claim_type.value, round_no, digest, line_count, state, error),
        )
    conn.commit()


def get_submission(
    conn: psycopg.Connection, year: int, period: int, claim_type: ClaimType
) -> dict | None:
    """The latest round: the one still moving, or the last one filed."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT * FROM submission
               WHERE period_year=%s AND period_no=%s AND claim_type=%s
               ORDER BY round_no DESC LIMIT 1""",
            (year, period, claim_type.value),
        )
        return cur.fetchone()


def approved_submissions(conn: psycopg.Connection) -> list[dict]:
    """Every period a human has approved and that has not been filed yet.

    Selected by state, never by date. `build` works on periods well behind today,
    so a submit that worked out "previous month" for itself would name a different
    month from the one that was approved, and file the wrong period into a portal
    with no undo. The approval already names its period; this reads it back.
    """
    with conn.cursor() as cur:
        cur.execute(
            """SELECT * FROM submission
               WHERE state = 'approved'
               ORDER BY period_year, period_no, claim_type"""
        )
        return cur.fetchall()


def unsettled_submissions(conn: psycopg.Connection) -> list[dict]:
    """Declarations whose click may have landed. Only AFAS can say."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT * FROM submission
               WHERE state IN ('in_flight', 'needs_reconciliation')
               ORDER BY period_year, period_no, claim_type"""
        )
        return cur.fetchall()


def approve_submission(
    conn: psycopg.Connection,
    year: int,
    period: int,
    claim_type: ClaimType,
    digest: str,
    actor: str,
) -> tuple[bool, str]:
    """Approve a period, but only if it still matches what was approved.

    The digest is re-derived from the ledger at approval time and compared with
    the one carried by the button. If days were added or removed since the card
    was posted, the approval is for different content and is refused -- an
    approval must never be replayable against a changed claim.

    `drafted` is left out on purpose. It means a dry run rehearsed the form, and a
    click on that card must not count once `DRY_RUN` is flipped.
    """
    now, count, noun = live_digest(conn, year, period, claim_type)
    if now != digest:
        return False, (
            f"the claim changed since this card was posted "
            f"(approved {digest}, now {now}); a fresh approval is needed"
        )

    with conn.cursor() as cur:
        cur.execute(
            """UPDATE submission SET state='approved', approved_by=%s, approved_at=now(),
                                     updated_at=now()
               WHERE period_year=%s AND period_no=%s AND claim_type=%s
                 AND state IN ('awaiting_approval','rejected')
               RETURNING id""",
            (actor, year, period, claim_type.value),
        )
        ok = cur.fetchone() is not None
    conn.commit()
    if not ok:
        return False, "this period is not awaiting approval (a dry run, already sent, or in flight)"
    return True, f"approved {count} {noun}(s)"


def reject_submission(
    conn: psycopg.Connection, year: int, period: int, claim_type: ClaimType
) -> bool:
    """False if it is no longer waiting on a human.

    An older card keeps its buttons after a newer one replaced it. A click on it
    must not rewrite a declaration that has gone in, or hide one still in flight
    from the run that has to settle it.
    """
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE submission SET state='rejected', last_error=NULL, updated_at=now()
               WHERE period_year=%s AND period_no=%s AND claim_type=%s
                 AND state IN ('awaiting_approval','approved')
               RETURNING id""",
            (year, period, claim_type.value),
        )
        ok = cur.fetchone() is not None
    conn.commit()
    return ok


def set_submission_state(
    conn: psycopg.Connection,
    year: int,
    period: int,
    claim_type: ClaimType,
    state: str,
    *,
    error: str | None = None,
    insite_ref: str | None = None,
    digest: str | None = None,
) -> None:
    """Move the round that is still open. A filed round is history and stays as it was."""
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE submission SET state=%s, last_error=%s,
                      insite_ref=COALESCE(%s, insite_ref),
                      lines_digest=COALESCE(%s, lines_digest), updated_at=now()
               WHERE period_year=%s AND period_no=%s AND claim_type=%s
                 AND state <> 'submitted'""",
            (state, error, insite_ref, digest, year, period, claim_type.value),
        )
    conn.commit()


def days_in_period(conn: psycopg.Connection, year: int, period: int) -> list[dict]:
    """Every recorded day in a period, whatever its state -- for the correction modal."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT day, claim_type, state, reasons FROM claim_day
               WHERE period_year=%s AND period_no=%s ORDER BY day""",
            (year, period),
        )
        return cur.fetchall()


def days_between(conn: psycopg.Connection, start: date, end: date) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            """SELECT day, claim_type, state, reasons FROM claim_day
               WHERE day >= %s AND day <= %s ORDER BY day""",
            (start, end),
        )
        return cur.fetchall()


def submitted_days(conn: psycopg.Connection) -> list[date]:
    """Days the ledger has seen AFAS hold as filed, unbounded in time.

    ``complete()`` requires every returned day to appear on the current claim-list
    read.  This is correct as long as AFAS retains all filed lines on *Mijn
    declaraties* indefinitely — which is the invariant this design assumes.  If
    AFAS ever scopes the list (a year filter, an archived period, a hand-deletion),
    ``_whole_list()`` will stall with ``PortalChanged`` on every run until an
    operator reconciles the ledger.  That is a recoverable, non-data-loss failure
    and fits "claim less, never more".  If it happens, scope this query to the same
    window AFAS uses so the two sides cannot drift.  A filed trip's or receipt's date
    counts too.
    """
    with conn.cursor() as cur:
        cur.execute(
            """SELECT day FROM claim_day WHERE state = 'submitted'
               UNION SELECT day FROM trip WHERE state = 'submitted'
               UNION SELECT day FROM receipt WHERE state = 'submitted'
               ORDER BY day"""
        )
        return [row["day"] for row in cur.fetchall()]


def mark_days_state(conn: psycopg.Connection, days: Sequence[date], state: DayState) -> None:
    """Advance a set of days, without disturbing anything already submitted."""
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE claim_day SET state=%s, updated_at=now()
               WHERE day = ANY(%s) AND state <> 'submitted'""",
            (state.value, list(days)),
        )
    conn.commit()


def question_day(conn: psycopg.Connection, day: date) -> None:
    """Out of the claim until a human answers: a day claimed ahead the calendar disagrees with.

    A submitted day is left exactly as it is. AFAS has no undo, so that one is
    for the employee and the manager to fix by hand.
    """
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE claim_day SET state='needs_input',
                      reasons = reasons || ARRAY['ahead_mismatch'], updated_at=now()
               WHERE day = %s AND state <> 'submitted'""",
            (day,),
        )
    conn.commit()


def request_ahead(conn: psycopg.Connection, year: int, period: int, actor: str) -> None:
    """Ask for a month to be claimed ahead. Asking again re-runs it, whatever became of it."""
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO ahead_request (period_year, period_no, state, requested_by)
               VALUES (%s, %s, 'pending', %s)
               ON CONFLICT (period_year, period_no) DO UPDATE SET
                   state = 'pending', requested_by = EXCLUDED.requested_by,
                   requested_at = now(), note = NULL, updated_at = now()""",
            (year, period, actor),
        )
    conn.commit()


def pending_ahead(conn: psycopg.Connection) -> list[tuple[int, int]]:
    with conn.cursor() as cur:
        cur.execute(
            """SELECT period_year, period_no FROM ahead_request WHERE state = 'pending'
               ORDER BY period_year, period_no"""
        )
        return [(r["period_year"], r["period_no"]) for r in cur.fetchall()]


def set_ahead_state(
    conn: psycopg.Connection, year: int, period: int, state: str, *, note: str | None = None
) -> None:
    """Move a request on. Once it is past pending, only the run that took it moves it."""
    taken = "pending" if state == "started" else "started"
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE ahead_request SET state=%s, note=%s, updated_at=now()
               WHERE period_year=%s AND period_no=%s AND state=%s""",
            (state, note, year, period, taken),
        )
    conn.commit()


def add_leave(
    conn: psycopg.Connection,
    kind: str,
    first: date,
    last: date,
    state: str,
    *,
    weekday: int | None = None,
    open_ended: bool = False,
    hours: str = "",
    balance: str = "",
) -> int:
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO leave_request
                   (kind, first_day, last_day, weekday, open_ended, hours, balance, state)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (kind, first, last, weekday, open_ended, hours, balance, state),
        )
        row_id = cur.fetchone()["id"]
    conn.commit()
    return row_id


def leave_rows(conn: psycopg.Connection, since: date) -> list[dict]:
    """Every row still in play: not stale and not over before ``since``."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT * FROM leave_request WHERE state <> 'stale' AND last_day >= %s
               ORDER BY first_day, id""",
            (since,),
        )
        return cur.fetchall()


def set_leave_state(
    conn: psycopg.Connection,
    row_id: int,
    state: str,
    *,
    was: Iterable[str],
    error: str | None = None,
) -> bool:
    """Move a row on only from a state it is expected in, so a click and a run cannot cross."""
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE leave_request SET state=%s, last_error=%s, updated_at=now()
               WHERE id=%s AND state = ANY(%s) RETURNING id""",
            (state, error, row_id, list(was)),
        )
        moved = cur.fetchone() is not None
    conn.commit()
    return moved


def set_leave_slack_ts(conn: psycopg.Connection, row_id: int, ts: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE leave_request SET slack_ts=%s, updated_at=now() WHERE id=%s", (ts, row_id)
        )
    conn.commit()


def decide_leave(conn: psycopg.Connection, row_id: int, actor: str, approve: bool) -> bool:
    """Approve or reject a request still waiting for a decision. False if it is not."""
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE leave_request SET state=%s, decided_by=%s, decided_at=now(), updated_at=now()
               WHERE id=%s AND kind='range' AND state='awaiting_approval' RETURNING id""",
            ("approved" if approve else "rejected", actor, row_id),
        )
        decided = cur.fetchone() is not None
    conn.commit()
    return decided


def move_leave_series(conn: psycopg.Connection, row_id: int, last: date, open_ended: bool) -> None:
    """A weekly series ends somewhere else now. Its first day and weekday stay."""
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE leave_request SET last_day=%s, open_ended=%s, updated_at=now()
               WHERE id=%s AND kind='weekly'""",
            (last, open_ended, row_id),
        )
    conn.commit()


def document_fetched(conn: psycopg.Connection, kind: str, year: int) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM fetched_document WHERE kind = %s AND year = %s", (kind, year))
        return cur.fetchone() is not None


def record_document(conn: psycopg.Connection, kind: str, year: int, sha256: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO fetched_document (kind, year, sha256) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (kind, year, sha256),
        )
    conn.commit()

"""Block Kit payloads and the approval encoding."""

from datetime import date
from decimal import Decimal

import pytest

from afas_declaraties.models import ClaimType
from afas_declaraties.slack_blocks import (
    APPROVE,
    CORRECT,
    REJECT,
    SEP,
    approval_card,
    corrections_modal,
    decided_card,
    decision_value,
    parse_decision_value,
    trip_card,
    weekly_digest,
)

DAYS = [date(2026, 8, 13), date(2026, 8, 31)]


def test_decision_value_round_trips():
    v = decision_value(2026, 8, ClaimType.COMMUTE, "abc123")
    assert parse_decision_value(v) == (2026, 8, ClaimType.COMMUTE, "abc123")


@pytest.mark.parametrize("bad", ["2026|8|commute", "2026|8|commute|d|extra", "", "garbage"])
def test_malformed_decision_values_are_refused(bad):
    """A value with the wrong arity is a bug or a forged click, never a decision."""
    with pytest.raises(ValueError):
        parse_decision_value(bad)


def test_approve_button_carries_the_digest():
    blocks = approval_card(
        year=2026,
        period=8,
        claim_type=ClaimType.COMMUTE,
        days=DAYS,
        digest="deadbeef",
        unresolved=[],
        dry_run=False,
    )
    actions = next(b for b in blocks if b["type"] == "actions")
    approve = next(e for e in actions["elements"] if e["action_id"] == APPROVE)
    assert approve["value"].endswith("deadbeef")
    assert "confirm" in approve, "an irreversible action needs a confirm dialog"


def test_dropped_days_are_named_on_the_approval_card():
    """A day omitted for lack of an answer must be visible at approval time."""
    blocks = approval_card(
        year=2026,
        period=8,
        claim_type=ClaimType.COMMUTE,
        days=DAYS,
        digest="d",
        unresolved=[date(2026, 8, 20)],
        dry_run=True,
    )
    text = " ".join(str(b) for b in blocks)
    assert "20-08" in text
    assert "Left out" in text


def test_the_card_names_days_left_out_after_reading_afas():
    """Approving "2 days" means little if the reader cannot see what was skipped."""
    blocks = approval_card(
        year=2026,
        period=8,
        claim_type=ClaimType.HOME,
        days=DAYS,
        digest="d",
        unresolved=[],
        dry_run=False,
        already=[date(2026, 8, 3)],
        unrecorded=[date(2026, 8, 4)],
        open_drafts=[date(2026, 6, 2)],
    )
    text = " ".join(str(b) for b in blocks)
    assert "Already in AFAS* (1): 03-08" in text
    assert "Not recorded* (1): 04-08" in text
    assert "Open draft in AFAS* (1): 02-06" in text


def test_a_clean_card_has_no_warning_sections():
    blocks = approval_card(
        year=2026,
        period=8,
        claim_type=ClaimType.HOME,
        days=DAYS,
        digest="d",
        unresolved=[],
        dry_run=False,
    )
    text = " ".join(str(b) for b in blocks)
    assert "Already in AFAS" not in text
    assert "Not recorded" not in text
    assert "Open draft" not in text


def test_dry_run_is_stated_on_the_card():
    blocks = approval_card(
        year=2026,
        period=8,
        claim_type=ClaimType.HOME,
        days=DAYS,
        digest="d",
        unresolved=[],
        dry_run=True,
    )
    assert "DRY RUN" in " ".join(str(b) for b in blocks)


def test_a_dry_card_cannot_be_approved_or_rejected():
    """A decision on a rehearsal must not outlive the flip to live."""
    blocks = approval_card(
        year=2026,
        period=8,
        claim_type=ClaimType.HOME,
        days=DAYS,
        digest="d",
        unresolved=[],
        dry_run=True,
    )
    actions = next(b for b in blocks if b["type"] == "actions")
    assert [e["action_id"] for e in actions["elements"]] == [CORRECT]


def test_a_top_up_card_says_it_is_one():
    """A second card for a month already filed must not read as the same claim twice."""
    blocks = approval_card(
        year=2026,
        period=8,
        claim_type=ClaimType.HOME,
        days=DAYS,
        digest="d",
        unresolved=[],
        dry_run=False,
        top_up=True,
    )
    assert blocks[0]["text"]["text"] == "Work-from-home claim — 08/2026 (top-up)"


def test_a_decided_card_keeps_what_it_said_and_loses_its_buttons():
    """Approving once wiped the card, and with it the days it said it left out."""
    blocks = approval_card(
        year=2026,
        period=8,
        claim_type=ClaimType.HOME,
        days=DAYS,
        digest="d",
        unresolved=[],
        dry_run=False,
        unrecorded=[date(2026, 8, 4)],
    )
    decided = decided_card(blocks, "Approved by <@U1>")
    assert decided[:-1] == [b for b in blocks if b["type"] != "actions"]
    assert decided[-1]["text"]["text"] == "Approved by <@U1>"
    assert "Not recorded* (1): 04-08" in str(decided)


def test_corrections_modal_block_ids_parse_back_to_dates():
    rows = [{"day": d, "claim_type": "commute", "state": "planned", "reasons": []} for d in DAYS]
    modal = corrections_modal(rows, private_metadata="period|2026|8")
    ids = [b["block_id"] for b in modal["blocks"]]
    assert [date.fromisoformat(i.split(SEP, 1)[1]) for i in ids] == DAYS


def test_untouched_days_are_optional_inputs():
    """Every input is optional so leaving a day alone means 'no change'."""
    rows = [{"day": DAYS[0], "claim_type": None, "state": "needs_input", "reasons": ["x"]}]
    modal = corrections_modal(rows, private_metadata="week|2026-08-31")
    assert modal["blocks"][0]["optional"] is True


def test_weekly_digest_leads_with_unresolved_days():
    rows = [
        {"day": DAYS[0], "claim_type": "commute", "state": "planned", "reasons": []},
        {
            "day": DAYS[1],
            "claim_type": None,
            "state": "needs_input",
            "reasons": ["booking_withdrawn"],
        },
    ]
    text = " ".join(str(b) for b in weekly_digest(rows, week_start=date(2026, 8, 31)))
    assert "Undecided" in text and "booking_withdrawn" in text


TRIPS = [
    {
        "id": 7,
        "day": date(2026, 9, 3),
        "km": Decimal("42.50"),
        "transport": "11",
        "origin": "Office",
        "destination": "Venue <b>",
        "purpose": "Team day",
        "state": "confirmed",
    },
    {
        "id": 8,
        "day": date(2026, 9, 3),
        "km": Decimal("8.00"),
        "transport": "11",
        "origin": "Venue",
        "destination": "Home",
        "purpose": "Back",
        "state": "confirmed",
    },
]


def test_a_trip_card_shows_every_trip_it_would_file():
    blocks = trip_card(
        year=2026, period=9, trips=TRIPS, digest="d", dry_run=False, routes={7: "38,2"}
    )
    assert blocks[1]["fields"][1]["text"] == "*Kilometres*\n50,50"
    assert blocks[2]["text"]["text"].splitlines() == [
        "• Thu 03-09-2026 · *42,50 km* · Office → Venue &lt;b&gt; · Team day "
        "_(petrol car, AFAS route 38,2 km)_",
        "• Thu 03-09-2026 · *8,00 km* · Venue → Home · Back _(petrol car)_",
    ]


def test_approving_a_trip_card_is_bound_to_its_digest_and_says_there_is_no_draft():
    blocks = trip_card(year=2026, period=9, trips=TRIPS, digest="abc123", dry_run=False)
    approve, reject = next(b for b in blocks if b["type"] == "actions")["elements"]
    assert (approve["action_id"], reject["action_id"]) == (APPROVE, REJECT)
    assert parse_decision_value(approve["value"]) == (2026, 9, ClaimType.TRIP, "abc123")
    assert "cannot be undone" in approve["confirm"]["text"]["text"]


def test_a_dry_trip_card_has_nothing_to_decide():
    blocks = trip_card(year=2026, period=9, trips=TRIPS, digest="d", dry_run=True)
    assert not [b for b in blocks if b["type"] == "actions"]
    assert "DRY RUN" in str(blocks)


def test_weekly_digest_shows_the_trips_recorded_that_week():
    rows = [{"day": DAYS[0], "claim_type": "commute", "state": "planned", "reasons": []}]
    text = str(weekly_digest(rows, week_start=date(2026, 8, 31), trips=TRIPS))
    assert ":car: *Trips*" in text and "*8,00 km* · Venue → Home · Back" in text

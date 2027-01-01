"""Core domain types.

Deliberately small and free of I/O so the classification rules can be tested
without a browser, a database or a Slack workspace.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation


class ClaimType(enum.StrEnum):
    """What is being claimed.

    Commute and home are mutually exclusive for a given date. Art. 31a lid 12
    Wet LB 1964 bars claiming the commute exemption and the working-from-home
    exemption on the same day, and the database enforces it as well as the code.
    A trip is business kilometres on top of whatever the day claims, never a
    second commute, so it can share a date with either, and several can.
    """

    COMMUTE = "commute"
    HOME = "home"
    TRIP = "trip"
    #: Parking paid by the employee, claimed by receipt: one declaration each.
    PARKING = "parking"


#: The claims a working day holds one of. Trips live in a table of their own.
DAY_CLAIMS = (ClaimType.COMMUTE, ClaimType.HOME)

#: The transport types the business-kilometre form reports, by AFAS code.
TRANSPORT = {
    "11": "petrol car",
    "12": "diesel car",
    "13": "(plug-in) hybrid",
    "14": "electric car",
    "15": "other fuel",
    "21": "motorbike",
}

#: Longest text a trip carries. The purpose is the Toelichting, kept short.
TRIP_TEXT_MAX = 100


def parse_trip(
    day: str, km: str, *, transport: str, origin: str, destination: str, purpose: str
) -> tuple[dict, dict[str, str]]:
    """A trip as typed, from the CLI or Slack. Returns its values and a problem per field."""
    trip = {
        "transport": transport,
        "origin": origin.strip(),
        "destination": destination.strip(),
        "purpose": purpose.strip(),
    }
    problems = {}
    try:
        trip["day"] = date.fromisoformat(day.strip())
    except ValueError:
        problems["day"] = "give the date as YYYY-MM-DD"
    try:
        trip["km"] = Decimal(km.strip().replace(",", "."))
    except InvalidOperation:
        trip["km"] = Decimal("NaN")
    value = trip["km"]
    if not (value.is_finite() and 0 < value < 1_000_000 and value.as_tuple().exponent >= -2):
        problems["km"] = "more than 0 km, with at most two decimals"
    if transport not in TRANSPORT:
        problems["transport"] = "one of " + ", ".join(f"{c} {n}" for c, n in TRANSPORT.items())
    for name in ("origin", "destination", "purpose"):
        if not 0 < len(trip[name]) <= TRIP_TEXT_MAX:
            problems[name] = f"1 to {TRIP_TEXT_MAX} characters"
    return trip, problems


#: Largest receipt photo kept. Slack sends phone photos at a few MB.
RECEIPT_MAX_BYTES = 10 * 1024 * 1024


def parse_receipt(day: str, amount: str, note: str) -> tuple[dict, dict[str, str]]:
    """A parking receipt as typed. Returns its values and a problem per field."""
    receipt: dict = {"note": note.strip()}
    problems = {}
    try:
        receipt["day"] = date.fromisoformat(day.strip())
        if receipt["day"] > date.today():
            problems["day"] = "a receipt is for a day that has passed"
    except ValueError:
        problems["day"] = "give the date as YYYY-MM-DD"
    try:
        receipt["amount"] = Decimal(amount.strip().replace(",", "."))
    except InvalidOperation:
        receipt["amount"] = Decimal("NaN")
    value = receipt["amount"]
    if not (value.is_finite() and 0 < value < 10_000 and value.as_tuple().exponent >= -2):
        problems["amount"] = "more than 0 euro, with at most two decimals"
    if not 0 < len(receipt["note"]) <= TRIP_TEXT_MAX:
        problems["note"] = f"1 to {TRIP_TEXT_MAX} characters"
    return receipt, problems


class DayState(enum.StrEnum):
    """Where a classified day is in its lifecycle."""

    PLANNED = "planned"  # classified, not yet confirmed
    NEEDS_INPUT = "needs_input"  # evidence missing or contradictory; ask a human
    CONFIRMED = "confirmed"  # a human said yes, or evidence was unambiguous
    EXCLUDED = "excluded"  # deliberately not claimed (leave, holiday, override)
    DRAFTED = "drafted"  # present on an InSite draft (post-Aanmaken)
    SUBMITTED = "submitted"  # Declaratie insturen done; irreversible
    FAILED = "failed"  # a run errored on this day; needs a look


class Verdict(enum.StrEnum):
    """The classifier's opinion about a single day."""

    OFFICE = "office"
    HOME = "home"
    ABSENT = "absent"  # leave, sick, public holiday: claim nothing
    AMBIGUOUS = "ambiguous"


#: Reason codes. A verdict without one is undebuggable three weeks later, which
#: is exactly when someone asks why a given day was or was not claimed.
class Reason(enum.StrEnum):
    BOOKING_PRESENT = "booking_present"
    NO_BOOKING = "no_booking"
    WEEKEND = "weekend"
    PUBLIC_HOLIDAY = "public_holiday"
    LEAVE_IN_CALENDAR = "leave_in_calendar"
    LEAVE_IN_AFAS = "leave_in_afas"
    HUMAN_OVERRIDE = "human_override"
    BOOKING_WITHDRAWN = "booking_withdrawn"  # was frozen office, booking now gone
    CALENDAR_DEGRADED = "calendar_degraded"  # feed unreachable or suspect
    PLANNED_AHEAD = "planned_ahead"  # claimed from the weekly pattern before it happened
    AHEAD_MISMATCH = "ahead_mismatch"  # claimed ahead, and the calendar disagreed afterwards


@dataclass(frozen=True)
class CalendarEvent:
    """One event as read from the calendar, normalised."""

    day: date
    subject: str
    all_day: bool
    show_as: str  # busy | free | tentative | oof
    organiser: str = ""

    def is_desk_booking(self, organisers: tuple[str, ...], prefixes: tuple[str, ...]) -> bool:
        """Three independent signals must agree before this counts as an office day.

        Matching on the subject alone is too weak: a meeting titled "Booking
        review" would read as a desk booking. Requiring the organiser and the
        all-day flag as well means a false positive needs three coincidences.
        """
        if not self.all_day:
            return False
        if organisers and not any(o.lower() in self.organiser.lower() for o in organisers):
            return False
        subject = self.subject.lower()
        return any(subject.startswith(p.lower()) for p in prefixes)

    def is_leave(self, prefixes: tuple[str, ...]) -> bool:
        """An all-day event titled as leave. It may show as busy, so oof alone would miss it."""
        subject = self.subject.lower()
        return self.all_day and any(subject.startswith(p.lower()) for p in prefixes)

    @property
    def is_out_of_office(self) -> bool:
        return self.show_as.lower() == "oof"


@dataclass
class DayClassification:
    """The classifier's output for one date, with its evidence attached."""

    day: date
    verdict: Verdict
    reasons: list[Reason] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)

    @property
    def claim_type(self) -> ClaimType | None:
        if self.verdict is Verdict.OFFICE:
            return ClaimType.COMMUTE
        if self.verdict is Verdict.HOME:
            return ClaimType.HOME
        return None

    @property
    def state(self) -> DayState:
        if self.verdict is Verdict.AMBIGUOUS:
            return DayState.NEEDS_INPUT
        if self.verdict is Verdict.ABSENT:
            return DayState.EXCLUDED
        return DayState.PLANNED

"""Block Kit payloads.

Kept free of I/O so the message and modal structure can be asserted in tests
without a workspace, and so the approval encoding has one definition.
"""

from __future__ import annotations

import calendar
from datetime import date

from .models import TRANSPORT, TRIP_TEXT_MAX, ClaimType

#: Separator for button values. Neither an ISO date, a period id nor a hex
#: digest can contain it, so parsing is unambiguous and a malformed value is a
#: bug or a forged click rather than something to coerce into a decision.
SEP = "|"

APPROVE = "period_approve"
REJECT = "period_reject"
CORRECT = "open_corrections"
MODAL_CALLBACK = "day_corrections"
ADD_TRIP = "add_trip"
TRIP_CALLBACK = "trip_add"
AHEAD = "claim_ahead"
ADD_RECEIPT = "add_receipt"
RECEIPT_CALLBACK = "receipt_add"
LEAVE_APPROVE = "leave_approve"
LEAVE_REJECT = "leave_reject"

_CHOICES = [
    ("office", "Office (commute)"),
    ("home", "Home"),
    ("absent", "Leave / not worked"),
]


def decision_value(year: int, period: int, claim_type: ClaimType, digest: str) -> str:
    return SEP.join([str(year), str(period), claim_type.value, digest])


def parse_decision_value(raw: str) -> tuple[int, int, ClaimType, str]:
    """Strict arity. A value that does not have exactly four parts is refused."""
    parts = raw.split(SEP)
    if len(parts) != 4:
        raise ValueError(f"malformed decision value: {raw!r}")
    year, period, claim, digest = parts
    return int(year), int(period), ClaimType(claim), digest


def approval_card(
    *,
    year: int,
    period: int,
    claim_type: ClaimType,
    days: list[date],
    digest: str,
    unresolved: list[date],
    dry_run: bool,
    already: list[date] | None = None,
    unrecorded: list[date] | None = None,
    open_drafts: list[date] | None = None,
    top_up: bool = False,
    ahead: list[date] | None = None,
) -> list[dict]:
    """The monthly ask. Everything that will be filed is shown before approval.

    A top-up carries days that came after the month was filed, as a declaration of its own.
    Days claimed ahead are named, because they had not happened when they were planned.
    """
    label = "commute" if claim_type is ClaimType.COMMUTE else "work-from-home"
    day_lines = "\n".join(f"• {d.strftime('%a %d-%m-%Y')}" for d in days) or "_no days_"
    title = f"{label.capitalize()} claim — {period:02d}/{year}" + (" (top-up)" if top_up else "")
    title += " (claimed ahead)" if ahead else ""

    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": title}},
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Days*\n{len(days)}"},
                {"type": "mrkdwn", "text": f"*Period*\n{period:02d}/{year}"},
            ],
        },
        {"type": "section", "text": {"type": "mrkdwn", "text": day_lines}},
    ]

    if unresolved:
        # Named explicitly: a day dropped for lack of an answer must be visible
        # at the moment of approval, not discovered on the payslip.
        missing = ", ".join(d.strftime("%d-%m") for d in unresolved)
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f":warning: *Left out* ({len(unresolved)}): {missing}\n"
                    "_These days were never decided and will not be claimed._",
                },
            }
        )

    for icon, title, listed, note in (
        (
            ":warning:",
            "Not recorded",
            unrecorded,
            "Not known as a home or office day, so not claimed.",
        ),
        (":white_check_mark:", "Already in AFAS", already, "Not claimed again on this card."),
        (":warning:", "Open draft in AFAS", open_drafts, "Blocks submitting this claim type."),
        (
            ":crystal_ball:",
            "Claimed ahead",
            ahead,
            "Planned from the weekly pattern before they happened. Each is checked against "
            "the calendar once it has passed, and a mismatch is asked about here.",
        ),
    ):
        if listed:
            names = ", ".join(d.strftime("%d-%m") for d in listed)
            blocks.append(
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"{icon} *{title}* ({len(listed)}): {names}\n_{note}_",
                    },
                }
            )

    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"digest `{digest}` · {'DRY RUN — nothing will be submitted' if dry_run else 'Approving submits the claim for good'}",
                }
            ],
        }
    )

    value = decision_value(year, period, claim_type, digest)
    correct = {
        "type": "button",
        "action_id": CORRECT,
        "text": {"type": "plain_text", "text": "Correct days"},
        "value": value,
    }
    # A rehearsal holds nothing to decide on, and a decision on one must not outlive
    # the flip to live.
    if dry_run:
        blocks.append({"type": "actions", "block_id": "period_decision", "elements": [correct]})
        return blocks

    blocks.append(
        {
            "type": "actions",
            "block_id": "period_decision",
            "elements": [
                *_decide(
                    value,
                    f"*{len(days)}* {label} days for period {period:02d}/{year}"
                    + (f", {len(ahead)} of them claimed ahead" if ahead else "")
                    + ". This cannot be undone and goes to your manager.",
                ),
                correct,
            ],
        }
    )
    return blocks


def _decide(value: str, consequence: str) -> list[dict]:
    """Approve and Reject, for a card that files something for good."""
    return [
        {
            "type": "button",
            "action_id": APPROVE,
            "style": "primary",
            "text": {"type": "plain_text", "text": "Approve and submit"},
            "value": value,
            "confirm": {
                "title": {"type": "plain_text", "text": "Submit for good?"},
                "text": {"type": "mrkdwn", "text": consequence},
                "confirm": {"type": "plain_text", "text": "Submit"},
                "deny": {"type": "plain_text", "text": "Cancel"},
            },
        },
        {
            "type": "button",
            "action_id": REJECT,
            "style": "danger",
            "text": {"type": "plain_text", "text": "Reject"},
            "value": value,
        },
    ]


def _escape(text: str) -> str:
    """Typed text, so a ``<`` cannot turn into a mention or a link."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _km(value) -> str:
    return f"{value:.2f}".replace(".", ",")


def _trip(t: dict, route: str = "") -> str:
    shown = f", AFAS route {route} km" if route else ""
    return (
        f"• {t['day'].strftime('%a %d-%m-%Y')} · *{_km(t['km'])} km* · "
        f"{_escape(t['origin'])} → {_escape(t['destination'])} · {_escape(t['purpose'])} "
        f"_({TRANSPORT.get(t['transport'], t['transport'])}{shown})_"
    )


def trip_card(
    *,
    year: int,
    period: int,
    trips: list[dict],
    digest: str,
    dry_run: bool,
    routes: dict[int, str] | None = None,
    already: list[date] | None = None,
    top_up: bool = False,
) -> list[dict]:
    """The ask for a month's business trips. Every trip it would file is on it.

    The form files a trip on its only button, with no draft behind it, so approving
    this is what sends each trip to the manager.
    """
    routes = routes or {}
    title = f"Trip claim — {period:02d}/{year}" + (" (top-up)" if top_up else "")
    total = sum(t["km"] for t in trips)
    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": title}},
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Trips*\n{len(trips)}"},
                {"type": "mrkdwn", "text": f"*Kilometres*\n{_km(total)}"},
                {"type": "mrkdwn", "text": f"*Period*\n{period:02d}/{year}"},
            ],
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": "\n".join(_trip(t, routes.get(t["id"], "")) for t in trips) or "_no trips_",
            },
        },
    ]
    if already:
        names = ", ".join(d.strftime("%d-%m") for d in already)
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f":white_check_mark: *Already in AFAS* ({len(already)}): {names}\n"
                    "_Not claimed again on this card._",
                },
            }
        )
    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"digest `{digest}` · "
                    + (
                        "DRY RUN — the form was filled and checked, nothing will be submitted"
                        if dry_run
                        else "Approving files each trip with your manager, with no draft first"
                    ),
                }
            ],
        }
    )
    if not dry_run:
        consequence = (
            f"*{len(trips)}* trip(s), {_km(total)} km, for period {period:02d}/{year}. "
            "Each goes straight to your manager and cannot be undone."
        )
        blocks.append(
            {
                "type": "actions",
                "block_id": "period_decision",
                "elements": _decide(
                    decision_value(year, period, ClaimType.TRIP, digest), consequence
                ),
            }
        )
    return blocks


def _receipt(r: dict) -> str:
    return (
        f"• {r['day'].strftime('%a %d-%m-%Y')} · *€ {_km(r['amount'])}* · "
        f"{_escape(r['note'])} _(photo: {_escape(r['file_name'])})_"
    )


def receipt_card(
    *,
    year: int,
    period: int,
    receipts: list[dict],
    digest: str,
    dry_run: bool,
    already: list[date] | None = None,
    top_up: bool = False,
) -> list[dict]:
    """The ask for a month's parking receipts. Every receipt it would file is on it.

    Like the trip form, the parking form files a claim on its only button with no
    draft behind it, so approving this sends each receipt to the manager.
    """
    title = f"Parking claim — {period:02d}/{year}" + (" (top-up)" if top_up else "")
    total = sum(r["amount"] for r in receipts)
    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": title}},
        {
            "type": "section",
            "fields": [
                {"type": "mrkdwn", "text": f"*Receipts*\n{len(receipts)}"},
                {"type": "mrkdwn", "text": f"*Total*\n€ {_km(total)}"},
                {"type": "mrkdwn", "text": f"*Period*\n{period:02d}/{year}"},
            ],
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": "\n".join(map(_receipt, receipts)) or "_none_"},
        },
    ]
    if already:
        names = ", ".join(d.strftime("%d-%m") for d in already)
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f":white_check_mark: *Already in AFAS* ({len(already)}): {names}\n"
                    "_Not claimed again on this card._",
                },
            }
        )
    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"digest `{digest}` · "
                    + (
                        "DRY RUN — the form was filled and checked, nothing will be submitted"
                        if dry_run
                        else "Approving files each receipt, photo attached, with your manager"
                    ),
                }
            ],
        }
    )
    if not dry_run:
        consequence = (
            f"*{len(receipts)}* receipt(s), € {_km(total)}, for period {period:02d}/{year}. "
            "Each goes straight to your manager and cannot be undone."
        )
        blocks.append(
            {
                "type": "actions",
                "block_id": "period_decision",
                "elements": _decide(
                    decision_value(year, period, ClaimType.PARKING, digest), consequence
                ),
            }
        )
    return blocks


def add_receipt_button() -> dict:
    return {
        "type": "button",
        "action_id": ADD_RECEIPT,
        "text": {"type": "plain_text", "text": "Add a parking receipt"},
        "value": "receipt",
    }


def receipt_modal() -> dict:
    """Record one parking receipt with its photo. Recording claims nothing: its card does."""
    return {
        "type": "modal",
        "callback_id": RECEIPT_CALLBACK,
        "title": {"type": "plain_text", "text": "Add a parking receipt"},
        "submit": {"type": "plain_text", "text": "Record"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            {
                "type": "input",
                "block_id": "day",
                "label": {"type": "plain_text", "text": "Date paid"},
                "element": {"type": "datepicker", "action_id": "value"},
            },
            _text_input("amount", "Total in euro", "As on the receipt, VAT included. e.g. 5,00"),
            _text_input("note", "Toelichting", "Where and why, short."),
            {
                "type": "input",
                "block_id": "file",
                "label": {"type": "plain_text", "text": "Receipt photo"},
                "element": {
                    "type": "file_input",
                    "action_id": "value",
                    "filetypes": ["jpg", "jpeg", "png", "pdf"],
                    "max_files": 1,
                },
            },
        ],
    }


def read_receipt_modal(values: dict) -> dict:
    """What was entered in :func:`receipt_modal`: the text fields and the file object."""
    picked = {block: (field.get("value") or {}) for block, field in values.items()}
    files = picked.get("file", {}).get("files") or []
    return {
        "day": picked.get("day", {}).get("selected_date") or "",
        "amount": picked.get("amount", {}).get("value") or "",
        "note": picked.get("note", {}).get("value") or "",
        "file": files[0] if files else None,
    }


def _span(first: date, last: date) -> str:
    if first == last:
        return first.strftime("%a %d-%m-%Y")
    return f"{first:%a %d-%m-%Y} to {last:%a %d-%m-%Y}"


def leave_card(
    *, row_id: int, first: date, last: date, days: int, hours: str, balance: str
) -> list[dict]:
    """The ask for one vacation request. Approving it files it in AFAS with the next run."""
    span = _span(first, last)
    fields = [
        {"type": "mrkdwn", "text": f"*Working days*\n{days}"},
        {"type": "mrkdwn", "text": f"*Hours (AFAS)*\n{_escape(hours)}"},
        {"type": "mrkdwn", "text": "*Type*\nVakantie"},
    ]
    if balance:
        fields.append({"type": "mrkdwn", "text": f"*Balance now*\n{_escape(balance)}"})
    return [
        {"type": "header", "text": {"type": "plain_text", "text": f"Leave request: {span}"}},
        {"type": "section", "fields": fields},
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": "From the calendar's leave events. Approving files it in AFAS "
                    "with the next leave run, for your manager to approve there.",
                }
            ],
        },
        {
            "type": "actions",
            "block_id": "leave_decision",
            "elements": [
                {
                    "type": "button",
                    "action_id": LEAVE_APPROVE,
                    "style": "primary",
                    "text": {"type": "plain_text", "text": "Approve and file"},
                    "value": str(row_id),
                    "confirm": {
                        "title": {"type": "plain_text", "text": "File this leave?"},
                        "text": {
                            "type": "mrkdwn",
                            "text": f"Vacation {span}, {_escape(hours)} hours, "
                            "goes to your manager in AFAS.",
                        },
                        "confirm": {"type": "plain_text", "text": "File"},
                        "deny": {"type": "plain_text", "text": "Cancel"},
                    },
                },
                {
                    "type": "button",
                    "action_id": LEAVE_REJECT,
                    "style": "danger",
                    "text": {"type": "plain_text", "text": "Reject"},
                    "value": str(row_id),
                },
            ],
        },
    ]


def series_card(
    *, first: date, last: date, weekday: int, open_ended: bool, parental: bool, link: str = ""
) -> list[dict]:
    """A day off every week, put once as one series. Filed by hand, so no buttons."""
    day = calendar.day_name[weekday]
    until = f"through at least {last:%d-%m-%Y}" if open_ended else f"to {last:%d-%m-%Y}"
    if parental:
        where = f"<{link}|parental leave portal>" if link else "parental leave portal"
        how = (
            f"This is parental leave (ouderschapsverlof). Request it in the AFAS {where} "
            f"as one roster change: begin {first:%d-%m-%Y}, end "
            + (
                f"your last {day} off (at least {last:%d-%m-%Y})"
                if open_ended
                else f"{last:%d-%m-%Y}"
            )
            + f", {day}. HR processes it once it is approved. HR needs to set nothing up "
            "first: the leave type and its balance are already in AFAS."
        )
    else:
        how = "File it in AFAS as one series, not as single days."
    return [
        {"type": "header", "text": {"type": "plain_text", "text": f"Weekly leave: {day}s"}},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"Every {day} from {first:%d-%m-%Y} {until}.\n{how}",
            },
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": "From the calendar's leave events. These days are never put "
                    "as vacation requests.",
                }
            ],
        },
    ]


def decided_card(blocks: list[dict], outcome: str) -> list[dict]:
    """The card once decided: its buttons give way to who decided what.

    The rest stays, so the days it left out are still on the card they were decided on.
    """
    kept = [b for b in blocks if b.get("type") != "actions"]
    return kept + [{"type": "section", "text": {"type": "mrkdwn", "text": outcome}}]


def ahead_value(year: int, period: int) -> str:
    return SEP.join([str(year), str(period)])


def parse_ahead_value(raw: str) -> tuple[int, int]:
    """Strict, like the decision value: a month this cannot read is refused."""
    parts = raw.split(SEP)
    if len(parts) != 2 or not all(p.isdigit() for p in parts) or not 1 <= int(parts[1]) <= 12:
        raise ValueError(f"malformed month value: {raw!r}")
    return int(parts[0]), int(parts[1])


def weekly_digest(
    rows: list[dict],
    *,
    week_start: date,
    trips: list[dict] | None = None,
    add_trip: bool = False,
    add_receipt: bool = False,
    ahead: tuple[int, int] | None = None,
) -> list[dict]:
    """The weekly review. Unresolved days lead, because they need an answer.

    ``ahead`` offers to claim the rest of that month now, for when it is due
    before it ends.
    """
    needs = [r for r in rows if r["state"] == "needs_input"]
    settled = [r for r in rows if r["state"] != "needs_input"]

    icon = {"commute": ":office:", "home": ":house:", None: ":palm_tree:"}
    lines = []
    for r in settled:
        lines.append(
            f"{icon.get(r['claim_type'], ':grey_question:')} "
            f"{r['day'].strftime('%a %d-%m')} — {r['claim_type'] or 'nothing'}"
        )

    blocks: list[dict] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"Week of {week_start.strftime('%d-%m-%Y')}"},
        },
        {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines) or "_no days_"}},
    ]

    if trips:
        listed = "\n".join(f"{_trip(t)} — {t['state']}" for t in trips)
        blocks.append(
            {"type": "section", "text": {"type": "mrkdwn", "text": f":car: *Trips*\n{listed}"}}
        )

    if needs:
        detail = "\n".join(
            f"• *{r['day'].strftime('%a %d-%m')}* — {', '.join(r.get('reasons') or []) or 'unknown'}"
            for r in needs
        )
        blocks.append(
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f":question: *Undecided — not claimed unless you answer*\n{detail}",
                },
            }
        )

    buttons = [
        {
            "type": "button",
            "action_id": CORRECT,
            "text": {"type": "plain_text", "text": "Correct days"},
            "value": f"week{SEP}{week_start.isoformat()}",
        }
    ]
    if add_trip:
        buttons.append(
            {
                "type": "button",
                "action_id": ADD_TRIP,
                "text": {"type": "plain_text", "text": "Add a trip"},
                "value": "trip",
            }
        )
    if add_receipt:
        buttons.append(add_receipt_button())
    if ahead:
        year, period = ahead
        buttons.append(
            {
                "type": "button",
                "action_id": AHEAD,
                "text": {
                    "type": "plain_text",
                    "text": f"Claim the rest of {calendar.month_name[period]} now",
                },
                "value": ahead_value(year, period),
                "confirm": {
                    "title": {"type": "plain_text", "text": "Claim ahead?"},
                    "text": {
                        "type": "mrkdwn",
                        "text": f"The working days left in {period:02d}/{year} are claimed now, "
                        "before they happen: office on the booking weekdays, home on the "
                        "rest, leave left out. A card to approve follows.",
                    },
                    "confirm": {"type": "plain_text", "text": "Claim ahead"},
                    "deny": {"type": "plain_text", "text": "Cancel"},
                },
            }
        )
    blocks.append({"type": "actions", "block_id": "week_actions", "elements": buttons})
    return blocks


def _text_input(block_id: str, label: str, hint: str) -> dict:
    return {
        "type": "input",
        "block_id": block_id,
        "label": {"type": "plain_text", "text": label},
        "hint": {"type": "plain_text", "text": hint},
        "element": {
            "type": "plain_text_input",
            "action_id": "value",
            "max_length": TRIP_TEXT_MAX,
        },
    }


def trip_modal(transport: str = "") -> dict:
    """Record one business trip. Recording claims nothing: its month's card does."""
    options = [
        {"text": {"type": "plain_text", "text": f"{code} {name}"}, "value": code}
        for code, name in TRANSPORT.items()
    ]
    vehicle = {"type": "static_select", "action_id": "value", "options": options}
    if transport in TRANSPORT:
        vehicle["initial_option"] = next(o for o in options if o["value"] == transport)
    return {
        "type": "modal",
        "callback_id": TRIP_CALLBACK,
        "title": {"type": "plain_text", "text": "Add a trip"},
        "submit": {"type": "plain_text", "text": "Record"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            {
                "type": "input",
                "block_id": "day",
                "label": {"type": "plain_text", "text": "Date"},
                "element": {"type": "datepicker", "action_id": "value"},
            },
            _text_input("origin", "From", "A full address, or a town."),
            _text_input("destination", "To", "A full address, or a town."),
            _text_input(
                "km",
                "Kilometres",
                "Business km only: on an office day, just the km on top of the commute.",
            ),
            _text_input("purpose", "Purpose", "Short. It goes in the Toelichting."),
            {
                "type": "input",
                "block_id": "transport",
                "label": {"type": "plain_text", "text": "Transport"},
                "element": vehicle,
            },
        ],
    }


def read_trip_modal(values: dict) -> dict[str, str]:
    """What was typed in :func:`trip_modal`, by field, as text."""
    picked = {block: (field.get("value") or {}) for block, field in values.items()}
    return {
        "day": picked.get("day", {}).get("selected_date") or "",
        "transport": ((picked.get("transport", {}).get("selected_option")) or {}).get("value", ""),
        **{
            name: picked.get(name, {}).get("value") or ""
            for name in ("origin", "destination", "km", "purpose")
        },
    }


def corrections_modal(days: list[dict], *, private_metadata: str) -> dict:
    """One radio group per day. Leaving a day untouched changes nothing."""
    blocks = []
    for r in days:
        d: date = r["day"]
        current = r.get("claim_type")
        initial = {"commute": "office", "home": "home", None: "absent"}.get(current)
        options = [
            {"text": {"type": "plain_text", "text": text}, "value": val} for val, text in _CHOICES
        ]
        element = {"type": "radio_buttons", "action_id": "choice", "options": options}
        if initial:
            element["initial_option"] = next(o for o in options if o["value"] == initial)
        blocks.append(
            {
                "type": "input",
                "block_id": f"day{SEP}{d.isoformat()}",
                "optional": True,
                "label": {"type": "plain_text", "text": d.strftime("%A %d-%m-%Y")},
                "element": element,
            }
        )

    return {
        "type": "modal",
        "callback_id": MODAL_CALLBACK,
        "private_metadata": private_metadata,
        "title": {"type": "plain_text", "text": "Correct days"},
        "submit": {"type": "plain_text", "text": "Save"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": blocks
        or [{"type": "section", "text": {"type": "mrkdwn", "text": "_Nothing to correct._"}}],
    }

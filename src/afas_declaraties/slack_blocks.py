"""Block Kit payloads.

Kept free of I/O so the message and modal structure can be asserted in tests
without a workspace, and so the approval encoding has one definition.
"""

from __future__ import annotations

import calendar
from datetime import date

from .models import ClaimType

#: Separator for button values. Neither an ISO date, a period id nor a hex
#: digest can contain it, so parsing is unambiguous and a malformed value is a
#: bug or a forged click rather than something to coerce into a decision.
SEP = "|"

APPROVE = "period_approve"
REJECT = "period_reject"
CORRECT = "open_corrections"
MODAL_CALLBACK = "day_corrections"
AHEAD = "claim_ahead"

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
                {
                    "type": "button",
                    "action_id": APPROVE,
                    "style": "primary",
                    "text": {"type": "plain_text", "text": "Approve and submit"},
                    "value": value,
                    "confirm": {
                        "title": {"type": "plain_text", "text": "Submit for good?"},
                        "text": {
                            "type": "mrkdwn",
                            "text": f"*{len(days)}* {label} days for period {period:02d}/{year}"
                            + (f", {len(ahead)} of them claimed ahead" if ahead else "")
                            + ". This cannot be undone and goes to your manager.",
                        },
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
                correct,
            ],
        }
    )
    return blocks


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
    rows: list[dict], *, week_start: date, ahead: tuple[int, int] | None = None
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

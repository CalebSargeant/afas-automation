"""Runtime configuration, read once from the environment and validated.

Nothing here has a tenant-specific default. Every identifying value -- the
portal hostname, the 1Password vault, the Slack channel, the approver list --
arrives from the environment, because this repository is public.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date


class ConfigError(RuntimeError):
    """The environment is not fit to run against."""


WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _weekdays(name: str) -> frozenset[int]:
    """``mon,thu`` as weekday numbers, Monday 0. A name it does not know is refused."""
    names = [n.strip().lower() for n in os.environ.get(name, "").split(",") if n.strip()]
    unknown = [n for n in names if n not in WEEKDAYS]
    if unknown:
        raise ConfigError(f"{name} takes {','.join(WEEKDAYS)}, not {','.join(unknown)}")
    return frozenset(WEEKDAYS.index(n) for n in names)


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _require(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is required")
    return value


@dataclass(frozen=True)
class Config:
    database_url: str
    insite_host: str
    op_item: str
    op_vault: str
    slack_bot_token: str
    slack_app_token: str
    slack_channel: str
    approver_ids: frozenset[str]
    dry_run: bool
    profile_dir: str
    booking_organisers: tuple[str, ...]
    booking_prefixes: tuple[str, ...]
    excluded_dates: frozenset[date] = field(default_factory=frozenset)
    leave_prefixes: tuple[str, ...] = ("Leave/verlof",)

    #: Where the calendar is read from. ``owa`` drives Outlook Web with
    #: Playwright; ``mcp`` reads it over the Microsoft 365 MCP connector and
    #: needs no browser at all. There is deliberately no automatic fallback
    #: between them: silently swapping the source a claim is derived from is
    #: how "the read failed" turns into "there were no office days".
    calendar_source: str = "owa"
    #: The zone a calendar event's local date is decided in.
    timezone: str = "Europe/Amsterdam"
    #: Treat a working window with no calendar entries at all as a question
    #: rather than as evidence. See :func:`calendar_mcp.read_range`.
    require_calendar_events: bool = True
    #: The weekdays a desk is booked, Monday 0. Claiming a month ahead plans these
    #: as office days and the other working days as home.
    booking_weekdays: frozenset[int] = field(default_factory=frozenset)

    #: Page slugs, configurable because they are publication names chosen by
    #: the employer and differ per environment.
    commute_page: str = ""
    home_page: str = ""
    #: The employee's list of declaration lines, read to see what AFAS holds.
    claims_page: str = ""

    #: The jaaropgaaf: the InSite page that lists it, and the tax pack it goes to.
    documents_page: str = ""
    tax_intake_url: str = ""
    tax_intake_token: str = ""
    tax_intake_item: str = "jaaropgaaf-afas"

    #: Business trips by the kilometre. Off unless switched on, and DRY_RUN still
    #: applies. On that form Aanmaken files the claim: there is no draft.
    trips_enabled: bool = False
    #: The whole path of the business-kilometre form, employer-chosen.
    trip_page: str = ""
    #: The transport type `trip add` records when it is not given, an AFAS code.
    trip_transport: str = ""
    #: The text of the claim-list link to the parking receipt form. Empty turns
    #: receipts off. Aanmaken on that form files the claim: there is no draft.
    parking_form: str = ""

    #: Leave. The request form's path; empty turns booking leave off.
    leave_page: str = ""
    #: The list of leave AFAS holds, read so a booked day is never asked for again.
    leave_list_page: str = ""
    #: Where parental leave is requested, linked from a weekly series card.
    parental_leave_page: str = ""
    #: The weekdays a weekly series of leave is parental leave, Monday 0.
    parental_weekdays: frozenset[int] = field(default_factory=frozenset)
    #: How far ahead the calendar is read for leave.
    leave_horizon_weeks: int = 26

    #: On when another service holds the Slack app's socket and passes the
    #: clicks on: slackd then serves them over HTTP, checked with the signing
    #: secret, instead of opening a Socket Mode connection of its own.
    slack_http: bool = False
    slack_signing_secret: str = ""

    @classmethod
    def from_env(cls) -> Config:
        dry_run = _bool("DRY_RUN", True)
        approvers = frozenset(
            # Slack ids are case-sensitive; never normalise them.
            p.strip()
            for p in os.environ.get("SLACK_APPROVER_IDS", "").split(",")
            if p.strip()
        )
        # An empty allowlist means "anybody who can see the channel may spend
        # money". That is a misconfiguration, not a permissive default, so it
        # is refused rather than silently accepted.
        if not dry_run and not approvers:
            raise ConfigError(
                "SLACK_APPROVER_IDS is empty while DRY_RUN=false: refusing to start, "
                "because any channel member could approve a real submission"
            )

        excluded = frozenset(
            date.fromisoformat(d.strip())
            for d in os.environ.get("EXCLUDED_DATES", "").split(",")
            if d.strip()
        )

        # An unrecognised source is refused rather than defaulted. Quietly
        # falling back to the browser because CALENDAR_SOURCE was misspelt
        # would look like the setting had been ignored, which is exactly the
        # kind of thing nobody notices until a month of claims is wrong.
        source = os.environ.get("CALENDAR_SOURCE", "owa").strip().lower()
        if source not in {"owa", "mcp"}:
            raise ConfigError(f"CALENDAR_SOURCE must be 'owa' or 'mcp', not {source!r}")

        return cls(
            database_url=_require("DATABASE_URL"),
            insite_host=_require("INSITE_HOST"),
            op_item=os.environ.get("OP_ITEM_NAME", "Microsoft"),
            op_vault=os.environ.get("OP_VAULT", "Private"),
            slack_bot_token=os.environ.get("SLACK_BOT_TOKEN", ""),
            slack_app_token=os.environ.get("SLACK_APP_TOKEN", ""),
            slack_channel=os.environ.get("SLACK_CHANNEL_ID", ""),
            approver_ids=approvers,
            dry_run=dry_run,
            profile_dir=os.environ.get("BROWSER_PROFILE_DIR", "/tmp/browser-profile"),
            booking_organisers=tuple(
                s.strip()
                for s in os.environ.get("BOOKING_ORGANISERS", "deskbird").split(",")
                if s.strip()
            ),
            booking_prefixes=tuple(
                s.strip()
                for s in os.environ.get("BOOKING_SUBJECT_PREFIXES", "Booking").split(",")
                if s.strip()
            ),
            excluded_dates=excluded,
            leave_prefixes=tuple(
                s.strip()
                for s in os.environ.get("LEAVE_SUBJECT_PREFIXES", "Leave/verlof").split(",")
                if s.strip()
            ),
            commute_page=_require("COMMUTE_PAGE_PATH"),
            home_page=_require("HOME_PAGE_PATH"),
            claims_page=os.environ.get("CLAIMS_PAGE_PATH", ""),
            calendar_source=source,
            timezone=os.environ.get("TZ", "Europe/Amsterdam"),
            require_calendar_events=_bool("REQUIRE_CALENDAR_EVENTS", True),
            booking_weekdays=_weekdays("BOOKING_WEEKDAYS"),
            documents_page=os.environ.get("DOCUMENTS_PAGE_PATH", "").strip(),
            tax_intake_url=os.environ.get("TAX_INTAKE_URL", "").strip(),
            tax_intake_token=os.environ.get("TAX_INTAKE_TOKEN", "").strip(),
            tax_intake_item=os.environ.get("TAX_INTAKE_ITEM", "").strip() or "jaaropgaaf-afas",
            trips_enabled=_bool("TRIPS_ENABLED", False),
            trip_page=os.environ.get("TRIP_PAGE_PATH", "").strip(),
            trip_transport=os.environ.get("TRIP_TRANSPORT", "").strip(),
            parking_form=os.environ.get("PARKING_FORM", "").strip(),
            leave_page=os.environ.get("LEAVE_PAGE_PATH", "").strip(),
            leave_list_page=os.environ.get("LEAVE_LIST_PATH", "").strip(),
            parental_leave_page=os.environ.get("PARENTAL_LEAVE_PATH", "").strip(),
            parental_weekdays=_weekdays("PARENTAL_LEAVE_WEEKDAYS"),
            leave_horizon_weeks=int(os.environ.get("LEAVE_HORIZON_WEEKS", "26")),
            slack_http=_bool("SLACK_HTTP", False),
            slack_signing_secret=os.environ.get("SLACK_SIGNING_SECRET", "").strip(),
        )

    def require_slack(self) -> None:
        name, value = (
            ("SLACK_SIGNING_SECRET", self.slack_signing_secret)
            if self.slack_http
            else ("SLACK_APP_TOKEN", self.slack_app_token)
        )
        if not self.slack_bot_token or not value:
            raise ConfigError(
                f"SLACK_BOT_TOKEN and {name} are required for Slack features "
                f"(SLACK_HTTP={str(self.slack_http).lower()})"
            )
        if not self.slack_channel:
            raise ConfigError("SLACK_CHANNEL_ID is required")

    def require_tax_intake(self) -> None:
        missing = [
            name
            for name, value in (
                ("DOCUMENTS_PAGE_PATH", self.documents_page),
                ("TAX_INTAKE_URL", self.tax_intake_url),
                ("TAX_INTAKE_TOKEN", self.tax_intake_token),
            )
            if not value
        ]
        if missing:
            raise ConfigError(f"{', '.join(missing)} required to fetch the jaaropgaaf")

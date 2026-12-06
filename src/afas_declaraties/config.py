"""Runtime configuration, read once from the environment and validated.

Nothing here has a tenant-specific default. Every identifying value -- the
portal hostname, the 1Password vault, the Slack channel, the approver list --
arrives from the environment, because this repository is public.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date, time


class ConfigError(RuntimeError):
    """The environment is not fit to run against."""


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


_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _clock(name: str, raw: str) -> time:
    m = _CLOCK.match(raw.strip())
    if m and int(m.group(1)) < 24 and int(m.group(2)) < 60:
        return time(int(m.group(1)), int(m.group(2)))
    raise ConfigError(f"{name} must be HH:MM, not {raw!r}")


def _work_hours() -> tuple[time, time]:
    raw = os.environ.get("HOLDS_WORK_HOURS", "08:30-17:30")
    start, _, end = raw.partition("-")
    hours = _clock("HOLDS_WORK_HOURS", start), _clock("HOLDS_WORK_HOURS", end)
    if hours[0] >= hours[1]:
        raise ConfigError(f"HOLDS_WORK_HOURS must start before it ends, not {raw!r}")
    return hours


def _weekdays(name: str) -> frozenset[int]:
    days = set()
    for part in os.environ.get(name, "").split(","):
        day = part.strip().lower()[:3]
        if not day:
            continue
        if day not in _WEEKDAYS:
            raise ConfigError(f"{name} takes day names like mon,thu, not {part.strip()!r}")
        days.add(_WEEKDAYS.index(day))
    return frozenset(days)


def _positive(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip() or str(default)
    if not raw.isdigit() or int(raw) < 1:
        raise ConfigError(f"{name} must be a whole number of days, not {raw!r}")
    return int(raw)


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

    #: Page slugs, configurable because they are publication names chosen by
    #: the employer and differ per environment.
    commute_page: str = ""
    home_page: str = ""
    #: The employee's list of declaration lines, read to see what AFAS holds.
    claims_page: str = ""

    #: Work calendar holds: family appointments shown as Busy in Outlook. A dry
    #: run of its own, because prod runs DRY_RUN=false for the claims.
    holds_dry_run: bool = True
    holds_days: int = 21
    holds_work_hours: tuple[time, time] = (time(8, 30), time(17, 30))
    holds_office_days: frozenset[int] = frozenset()
    holds_office_stop: time = time(16, 30)
    holds_subject: str = "Busy"
    icloud_username: str = ""
    icloud_app_password: str = ""
    family_calendar: str = ""

    #: The jaaropgaaf: the InSite page that lists it, and the tax pack it goes to.
    documents_page: str = ""
    tax_intake_url: str = ""
    tax_intake_token: str = ""
    tax_intake_item: str = "jaaropgaaf-afas"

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
            commute_page=_require("COMMUTE_PAGE_PATH"),
            home_page=_require("HOME_PAGE_PATH"),
            claims_page=os.environ.get("CLAIMS_PAGE_PATH", ""),
            calendar_source=source,
            timezone=os.environ.get("TZ", "Europe/Amsterdam"),
            require_calendar_events=_bool("REQUIRE_CALENDAR_EVENTS", True),
            # Only an explicit "false" writes to Outlook; a typo stays a dry run.
            holds_dry_run=os.environ.get("HOLDS_DRY_RUN", "true").strip().lower()
            not in {"0", "false", "no", "off"},
            holds_days=_positive("HOLDS_DAYS", 21),
            holds_work_hours=_work_hours(),
            holds_office_days=_weekdays("HOLDS_OFFICE_DAYS"),
            holds_office_stop=_clock(
                "HOLDS_OFFICE_STOP", os.environ.get("HOLDS_OFFICE_STOP", "").strip() or "16:30"
            ),
            holds_subject=os.environ.get("HOLDS_SUBJECT", "").strip() or "Busy",
            icloud_username=os.environ.get("ICLOUD_USERNAME", "").strip(),
            icloud_app_password=os.environ.get("ICLOUD_APP_PASSWORD", "").strip(),
            family_calendar=os.environ.get("FAMILY_CALENDAR", "").strip(),
            documents_page=os.environ.get("DOCUMENTS_PAGE_PATH", "").strip(),
            tax_intake_url=os.environ.get("TAX_INTAKE_URL", "").strip(),
            tax_intake_token=os.environ.get("TAX_INTAKE_TOKEN", "").strip(),
            tax_intake_item=os.environ.get("TAX_INTAKE_ITEM", "").strip() or "jaaropgaaf-afas",
        )

    def require_slack(self) -> None:
        if not self.slack_bot_token or not self.slack_app_token:
            raise ConfigError("SLACK_BOT_TOKEN and SLACK_APP_TOKEN are required for Slack features")
        if not self.slack_channel:
            raise ConfigError("SLACK_CHANNEL_ID is required")

    def require_holds(self) -> None:
        missing = [
            name
            for name, value in (
                ("ICLOUD_USERNAME", self.icloud_username),
                ("ICLOUD_APP_PASSWORD", self.icloud_app_password),
                ("FAMILY_CALENDAR", self.family_calendar),
            )
            if not value
        ]
        if missing:
            raise ConfigError(f"{', '.join(missing)} required for holds")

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

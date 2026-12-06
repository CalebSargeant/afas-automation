"""Writing holds into the work calendar through Outlook Web.

The Microsoft 365 connector only reads, and the tenant grants no app
registrations, so Outlook Web is the one place a hold can be written. Holds are
found in the same week view and ``aria-label`` strings :mod:`calendar_owa`
reads, made from the compose deeplink, and every write is read back from the week
view before it counts.

The parsing and the URL are pure and unit-tested. The page half has not been run
against the real Outlook yet, so a selector it cannot find raises instead of
guessing.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, time
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from .calendar_owa import _HARVEST_JS, _MONTHS, looks_like_event, read_week
from .holds import Hold, HoldsError, monday, when

logger = logging.getLogger(__name__)

COMPOSE_URL = "https://outlook.office.com/calendar/deeplink/compose"

_SAVE = re.compile(r"^\s*(save|opslaan)\s*$", re.IGNORECASE)
_DELETE = re.compile(r"^\s*(delete|verwijderen)\s*$", re.IGNORECASE)
_PRIVATE = re.compile(r"^\s*(private|privé)\s*$", re.IGNORECASE)

#: What follows the subject in a timed event's label:
#: ``9:00 AM to 10:30 AM, Monday, December 7, 2026, ...``
_TIMES = re.compile(
    r"(\d{1,2}):(\d{2})\s*([AP]M)?\s+to\s+(\d{1,2}):(\d{2})\s*([AP]M)?,\s*[^\W\d_]+,\s*"
    r"(" + "|".join(_MONTHS) + r")\s+(\d{1,2}),\s*(\d{4})\b",
    re.IGNORECASE,
)


def compose_url(hold: Hold) -> str:
    """The new-event form with the subject and times filled in.

    The times go as UTC with a ``Z``, so Outlook shows them in the mailbox's own zone.
    """

    def utc(moment: datetime) -> str:
        return f"{moment.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"

    query = {"subject": hold.subject, "startdt": utc(hold.start), "enddt": utc(hold.end)}
    return f"{COMPOSE_URL}?{urlencode(query, safe=':', quote_via=quote)}"


def _clock(hour: str, minute: str, half: str | None) -> time:
    h = int(hour)
    if half:
        h = h % 12 + (12 if half.upper() == "PM" else 0)
    return time(h, int(minute))


def parse_hold_label(label: str, subjects: Iterable[str], tz: ZoneInfo) -> Hold | None:
    """The hold a week-view label describes, or None when it is not one.

    It has to start with one of the bot's subjects, then a time range within one
    day. A recurring event never counts: the bot only makes single ones.
    """
    if "recurring event" in label.lower():
        return None
    for subject in subjects:
        if not label.startswith(f"{subject}, "):
            continue
        m = _TIMES.match(label, len(subject) + 2)
        if not m:
            continue
        h1, m1, p1, h2, m2, p2, month, day, year = m.groups()
        try:
            on = date(int(year), _MONTHS[month.lower()], int(day))
            start = datetime.combine(on, _clock(h1, m1, p1), tz)
            end = datetime.combine(on, _clock(h2, m2, p2), tz)
        except ValueError:
            continue
        if end > start:
            return Hold(start, end, subject)
    return None


def _css_string(text: str) -> str:
    """``text`` as a quoted CSS string, for an exact attribute match."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\a ")
    return f'"{escaped}"'


def _only(locator, what: str):
    """The one visible match, or a refusal: a second Delete button is not something to guess at."""
    visible = locator.filter(visible=True)
    visible.first.wait_for(timeout=15_000)
    if (count := visible.count()) != 1:
        raise HoldsError(f"expected one {what}, found {count}")
    return visible.first


class OutlookHolds:
    """The work calendar as :func:`holds.reconcile` sees it, through one signed-in page."""

    def __init__(
        self,
        page,
        subjects: Iterable[str],
        tz: ZoneInfo,
        answer_sign_in: Callable[[object], object] | None = None,
    ):
        self.page = page
        self.subjects = tuple(subjects)
        self.tz = tz
        self.answer_sign_in = answer_sign_in
        self._week: date | None = None
        self._labels: dict[Hold, str] = {}

    def seen(self, week: date) -> set[Hold] | None:
        _events, degraded = read_week(self.page, week, answer_sign_in=self.answer_sign_in)
        if degraded:
            raise HoldsError(f"Outlook did not show the week of {week:%d-%m}")
        labels = self.page.evaluate(_HARVEST_JS)
        self._week, self._labels = week, {}
        for label in labels:
            hold = parse_hold_label(label, self.subjects, self.tz)
            if hold and monday(hold.start.date()) == week:
                self._labels[hold] = label
        logger.info("holds: the week of %s shows %d hold(s)", week, len(self._labels))
        if not self._labels and not any(looks_like_event(x) for x in labels):
            return None
        return set(self._labels)

    def create(self, hold: Hold) -> None:
        # A page of its own: a deeplink form may close itself once saved.
        form = self.page.context.new_page()
        try:
            form.goto(compose_url(hold), wait_until="domcontentloaded", timeout=90_000)
            save = form.get_by_role("button", name=_SAVE).filter(visible=True).first
            save.wait_for(timeout=60_000)
            self._make_private(form)
            save.click()
            try:
                save.wait_for(state="hidden", timeout=30_000)
                # The form can close before the save went out, and closing the page cancels it.
                form.wait_for_timeout(3_000)
            except PlaywrightError:
                if not form.is_closed():
                    raise HoldsError(
                        f"Outlook kept the form for {when(hold, self.tz)} open after Save"
                    ) from None
        finally:
            if not form.is_closed():
                form.close()

        if hold not in (self.seen(monday(hold.start.date())) or set()):
            raise HoldsError(f"saved {when(hold, self.tz)}, but the week view does not show it")
        if ", busy" not in self._labels[hold].lower():
            logger.warning("holds: %s is in the calendar but not as Busy", when(hold, self.tz))

    def _make_private(self, form) -> None:
        toggle = form.get_by_role("button", name=_PRIVATE).filter(visible=True)
        if toggle.count() != 1:
            logger.info("holds: no Private toggle on the form; the hold is Busy, not private")
            return
        if toggle.get_attribute("aria-pressed") != "true":
            toggle.click()

    def delete(self, hold: Hold) -> None:
        week = monday(hold.start.date())
        if self._week != week:
            self.seen(week)
        label = self._labels.get(hold)
        if label is None:
            raise HoldsError(f"{when(hold, self.tz)} is not on the page to delete")
        event = self.page.locator(f"[aria-label={_css_string(label)}]").filter(visible=True)
        event.first.click(timeout=15_000)
        _only(self.page.get_by_role("button", name=_DELETE), "Delete button").click()
        # Outlook can ask once more, with a second Delete in a dialog.
        again = self.page.get_by_role("dialog").get_by_role("button", name=_DELETE)
        try:
            again.filter(visible=True).first.wait_for(timeout=5_000)
        except PlaywrightTimeout:
            pass
        else:
            again.filter(visible=True).first.click()
        # Reading the week again navigates, and must not cancel the delete on its way out.
        self.page.wait_for_timeout(3_000)
        if hold in (self.seen(week) or set()):
            raise HoldsError(f"deleted {when(hold, self.tz)}, but Outlook still shows it")

"""What AFAS itself holds, read from the employee's own claim list.

The ledger records what this app meant to do. Only the portal can say what
happened, and lines also get filed and deleted by hand, so nothing is filed
without looking first and nothing counts as filed until it shows up here.

A failed read raises rather than returning nothing. "The page did not load" and
"nothing has been filed" must stay different answers, or the first one
double-claims. Same rule as COMMON_MISTAKES #8, pointing the other way.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Locator, Page

from .config import ConfigError
from .insite import PortalChanged
from .models import DAY_CLAIMS, ClaimType

logger = logging.getLogger(__name__)

#: Still the employee's own draft: Aanmaken happened, Declaratie insturen did not.
STATUS_DRAFT = "Medewerker"
#: With the manager, or approved by them. Only these count as filed.
STATUS_FILED = frozenset({"Leidinggevende", "Akkoord"})

NEXT_PAGE = "Volgende"
PREVIOUS_PAGE = "Vorige"
# shortcut: 40 pages hold about 400 lines, some 18 months of claims. It raises when
# reached, and then the list needs a date filter rather than a bigger number.
MAX_PAGES = 40
PAGER_POLL_MS = 3_000
PAGER_POLLS = 10
#: Polls in a row without a change before a page with no clickable pager is the end.
END_POLLS = 3

_HEADER = "Boekingsdatum\tDatum\tStatus\tSoort declaratie"
_ROW = re.compile(r"(maandag|dinsdag|woensdag|donderdag|vrijdag|zaterdag|zondag)\t")
_DATE = re.compile(r"\d{2}-\d{2}-\d{4}")


@dataclass(frozen=True)
class FiledLine:
    """One declaration line as AFAS shows it."""

    day: date
    status: str
    claim_type: ClaimType | None  # None: a kind this app does not claim
    #: Aantal, read for trips only: their kilometres are what tells them apart.
    quantity: str | None = None


@dataclass(frozen=True)
class Position:
    """Where a set of days stands in AFAS, for one claim type."""

    filed: list[date]
    draft: list[date]
    absent: list[date]
    #: The other claim type, a status not known here (a rejection, say), or more
    #: than one line on the day. Not safe to file over, and not proof of filing either.
    conflict: list[date]
    #: Open draft lines of this claim type on days outside the set.
    other_drafts: list[date]


def _claim_type(soort: str) -> ClaimType | None:
    soort = soort.lower()
    if soort.startswith("woon-werk"):
        return ClaimType.COMMUTE
    if soort.startswith("thuiswerk"):
        return ClaimType.HOME
    if soort.startswith("zakelijke kilometers"):
        return ClaimType.TRIP
    if soort.startswith("parkeerkosten"):
        return ClaimType.PARKING
    return None


def _grid_lines(grid: str) -> list[FiledLine]:
    """A row that cannot be read raises: skipping it would under-report what is filed.

    A trip or parking line's date is taken from Datum, the field its form fills, falling back
    to Boekingsdatum, and its kilometres from Aantal, found by name in the header.
    A trip without them matches no trip, which stops trips and nothing else.
    """
    head, _, body = grid.partition("\n")
    columns = head.split("\t")[1:]
    amount = 5 + columns.index("Aantal") if "Aantal" in columns else None
    lines = []
    for raw in body.splitlines():
        row = raw.lstrip("\t ")
        if not _ROW.match(row):
            if "\t" in row and _DATE.search(row):
                raise PortalChanged(f"unreadable claim row: {row[:80]!r}")
            continue
        cells = [cell.strip() for cell in row.split("\t")]
        try:
            kind, booked, quantity = _claim_type(cells[4]), cells[1], None
            if kind in (ClaimType.TRIP, ClaimType.PARKING):
                # These forms fill Datum; Boekingsdatum is the day it was filed.
                booked = cells[2] if _DATE.fullmatch(cells[2]) else cells[1]
            if kind is ClaimType.TRIP:
                quantity = cells[amount] if amount is not None and amount < len(cells) else None
            day = datetime.strptime(booked, "%d-%m-%Y").date()
            lines.append(FiledLine(day, cells[3], kind, quantity))
        except (IndexError, ValueError) as exc:
            raise PortalChanged(f"unreadable claim row: {row[:80]!r}") from exc
    return lines


def parse_lines(text: str) -> list[FiledLine]:
    """Lines from one rendered page of the claim list.

    Columns: Dag, Boekingsdatum, Datum, Status, Soort declaratie, and more. An open
    draft shows in its own grid and again in the main one, so a line counts once per
    page unless one grid really holds it twice.
    """
    grids = text.replace("\n\t\n", "\t").split(_HEADER)
    if len(grids) < 2:
        raise PortalChanged("the claim list did not render the expected columns")

    counts: Counter[FiledLine] = Counter()
    for grid in grids[1:]:
        counts |= Counter(_grid_lines(grid))
    return list(counts.elements())


def _turn_page(page: Page, pager: Locator, text: str, name: str) -> str:
    """Click a pager and return the page it brought up.

    Only a disabled pager means the end. An enabled one that moves nothing is a slow
    or broken portal, and reading on would pass part of the list off as all of it,
    which makes a filed day look absent and gets it claimed twice.
    """
    pager.click(timeout=15_000)
    previous = text
    for _ in range(PAGER_POLLS):
        page.wait_for_timeout(PAGER_POLL_MS)
        current = page.inner_text("body")
        if current != text and current == previous:
            return current
        previous = current
    raise PortalChanged(f"a {name!r} pager is enabled but its page never settled")


def _live_pagers(page: Page, name: str) -> list[Locator]:
    pagers = page.get_by_role("button", name=name)
    return [
        pager
        for pager in (pagers.nth(i) for i in range(pagers.count()))
        if pager.is_visible() and pager.is_enabled()
    ]


def _settle(page: Page, text: str) -> str:
    """The page once END_POLLS reads in a row have not changed it."""
    quiet = 0
    for _ in range(PAGER_POLLS):
        page.wait_for_timeout(PAGER_POLL_MS)
        current = page.inner_text("body")
        quiet = quiet + 1 if current == text else 0
        text = current
        if quiet == END_POLLS:
            return text
    raise PortalChanged("the claim list never stopped changing")


def _rewind(page: Page, text: str) -> tuple[str, int]:
    """Every grid back on its first page, and how many pages that took.

    InSite reopens the main grid on the page the session last left it on, so every
    read after the first in a session starts on its last page.
    """
    for back in range(MAX_PAGES):
        live = _live_pagers(page, PREVIOUS_PAGE)
        if not live:
            text = _settle(page, text)
            live = _live_pagers(page, PREVIOUS_PAGE)
        if not live:
            return text, back
        text = _turn_page(page, live[0], text, PREVIOUS_PAGE)
    raise PortalChanged(f"the claim list was still paging back after {MAX_PAGES} pages")


def read_lines(page: Page, host: str, path: str) -> list[FiledLine]:
    """Every line on the claim list, across all its pagers, from each one's first page.

    A page can show its rows before its pager is ready. Taking that for the end
    passes the first page off as the whole list, so a page with nothing to click
    only ends the list once it has stopped changing.
    """
    if not path:
        raise ConfigError("CLAIMS_PAGE_PATH is required to read back what AFAS holds")

    page.goto(f"https://{host}{path}", wait_until="domcontentloaded", timeout=90_000)
    page.wait_for_timeout(7_000)

    # shortcut: a day entered twice is missed if the page break falls between the two,
    # because the same line also comes round again on every page of the other grid.
    seen: Counter[FiledLine] = Counter()
    text, back = _rewind(page, page.inner_text("body"))
    for turned in range(MAX_PAGES):
        seen |= Counter(parse_lines(text))

        live = _live_pagers(page, NEXT_PAGE)
        if not live:
            text = _settle(page, text)
            seen |= Counter(parse_lines(text))
            live = _live_pagers(page, NEXT_PAGE)
        if not live:
            # This account has filed before, so an empty list is a failed read.
            if not seen:
                raise PortalChanged("the claim list rendered no lines at all")
            lines = list(seen.elements())
            kinds = Counter(
                f"{ln.claim_type.value if ln.claim_type else 'other'}/{ln.status}" for ln in lines
            )
            logger.info(
                "readback: %d line(s) in AFAS on %d page(s) after paging back %d %s",
                len(lines),
                turned + 1,
                back,
                dict(sorted(kinds.items())),
            )
            # InSite reopens the grid where this leaves it, and from a reopened page Vorige does nothing.
            # Best effort, and it costs about 75 s on a long list. The read already succeeded, so
            # neither a stuck pager nor a Playwright timeout may throw its lines away; the next
            # read's own leading rewind still refuses to read a partial list.
            try:
                _rewind(page, text)
            except (PortalChanged, PlaywrightError):
                logger.warning("readback: could not page the claim list back to its start")
            return lines
        text = _turn_page(page, live[0], text, NEXT_PAGE)

    raise PortalChanged(f"the claim list was still paging after {MAX_PAGES} pages")


_LEAVE_HEADER = re.compile(r"Begin\s+Eind\s+Uren\s+Dagen\s+Soort")
_LEAVE_SPAN = re.compile(r"(\d{2}-\d{2}-\d{4}) \d{1,2}:\d{2}\s+(\d{2}-\d{2}-\d{4}) \d{1,2}:\d{2}")


def parse_leave(text: str) -> set[tuple[date, date]]:
    """Leave AFAS holds, as (first, last) days, from one page of the leave list.

    Columns: Jaar, Begin, Eind, Uren, Dagen, Soort, Reden. A date this cannot pair
    up raises, because a booked day read as free would be asked for twice.
    """
    grids = _LEAVE_HEADER.split(text)
    if len(grids) < 2:
        raise PortalChanged("the leave list did not render the expected columns")
    spans: set[tuple[date, date]] = set()
    for grid in grids[1:]:
        found = _LEAVE_SPAN.findall(grid)
        if len(_DATE.findall(grid)) != 2 * len(found):
            raise PortalChanged(f"the leave list holds {len(found)} readable row(s) and more dates")
        for first, last in found:
            spans.add(
                (
                    datetime.strptime(first, "%d-%m-%Y").date(),
                    datetime.strptime(last, "%d-%m-%Y").date(),
                )
            )
    return spans


def read_leave(page: Page, host: str, path: str) -> set[tuple[date, date]]:
    """Every leave span on the leave list, across its pages, the way read_lines reads."""
    if not path:
        raise ConfigError("LEAVE_LIST_PATH is required to read the leave AFAS holds")

    page.goto(f"https://{host}{path}", wait_until="domcontentloaded", timeout=90_000)
    page.wait_for_timeout(7_000)
    spans: set[tuple[date, date]] = set()
    text, _back = _rewind(page, page.inner_text("body"))
    for turned in range(MAX_PAGES):
        spans |= parse_leave(text)
        live = _live_pagers(page, NEXT_PAGE)
        if not live:
            text = _settle(page, text)
            spans |= parse_leave(text)
            live = _live_pagers(page, NEXT_PAGE)
        if not live:
            logger.info("readback: %d leave span(s) on %d page(s)", len(spans), turned + 1)
            return spans
        text = _turn_page(page, live[0], text, NEXT_PAGE)
    raise PortalChanged(f"the leave list was still paging after {MAX_PAGES} pages")


def complete(lines: list[FiledLine], filed: Iterable[date]) -> list[FiledLine]:
    """``lines``, if they hold every day AFAS is known to hold as filed.

    A filed line stays on the list, so a read without one of them stopped short,
    and a decision taken from it would read a filed day it missed as absent.
    """
    missing = sorted(set(filed) - {line.day for line in lines})
    if missing:
        raise PortalChanged(
            f"the claim list came back short: {len(missing)} day(s) the ledger has as filed "
            f"are not on it ({missing[0]:%d-%m-%Y} to {missing[-1]:%d-%m-%Y}), so nothing "
            "was decided from it"
        )
    return lines


def position(lines: Iterable[FiledLine], claim_type: ClaimType, days: Iterable[date]) -> Position:
    """Sort ``days`` by what AFAS shows for them. A trip on a day is no claim of the day's."""
    wanted = set(days)
    by_day: dict[date, list[FiledLine]] = {}
    for line in lines:
        if line.claim_type in DAY_CLAIMS:
            by_day.setdefault(line.day, []).append(line)

    filed, draft, absent, conflict = [], [], [], []
    for day in sorted(wanted):
        here = by_day.get(day, [])
        if not here:
            absent.append(day)
        elif len(here) > 1 or here[0].claim_type is not claim_type:
            conflict.append(day)
        elif here[0].status == STATUS_DRAFT:
            draft.append(day)
        elif here[0].status in STATUS_FILED:
            filed.append(day)
        else:
            conflict.append(day)

    other_drafts = sorted(
        day
        for day, here in by_day.items()
        if day not in wanted
        and any(line.claim_type is claim_type and line.status == STATUS_DRAFT for line in here)
    )
    return Position(filed, draft, absent, conflict, other_drafts)


def _amount(text: str | None) -> Decimal | None:
    try:
        value = Decimal((text or "").replace(",", "."))
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def trip_position(
    lines: Iterable[FiledLine],
    trips: Iterable[tuple[date, Decimal]],
    settled: Iterable[tuple[date, Decimal]] = (),
) -> Position:
    """Sort trips, given as (date, km), by what AFAS shows for them.

    `settled` are trips the ledger already holds as filed. Each takes one
    matching line off what AFAS shows for its date, so an earlier trip on the
    same date does not count against a new one; only the leftover lines decide.

    The list shows a trip's date and kilometres, not which trip it was, so the
    trips on one date stand together: filed when AFAS holds exactly their
    kilometres with the manager, absent when it holds no trip that day, and in
    conflict otherwise. A date comes back once per trip. The form has no draft.
    """
    wanted: dict[date, list[Decimal]] = {}
    for day, km in trips:
        wanted.setdefault(day, []).append(Decimal(str(km)))
    held: dict[date, list[FiledLine]] = {}
    for line in lines:
        if line.claim_type is ClaimType.TRIP:
            held.setdefault(line.day, []).append(line)
    for day, km in settled:
        here = held.get(day, [])
        for i, line in enumerate(here):
            if _amount(line.quantity) == Decimal(str(km)) and line.status in STATUS_FILED:
                del here[i]
                break

    filed, absent, conflict = [], [], []
    for day, kms in sorted(wanted.items()):
        here = held.get(day, [])
        amounts = [_amount(line.quantity) for line in here]
        if not here:
            bucket = absent
        elif (
            all(line.status in STATUS_FILED for line in here)
            and None not in amounts
            and sorted(amounts) == sorted(kms)
        ):
            bucket = filed
        else:
            bucket = conflict
        bucket.extend([day] * len(kms))
    return Position(filed, [], absent, conflict, [])


def receipt_position(
    lines: Iterable[FiledLine], receipts: Iterable[date], settled: Iterable[date] = ()
) -> Position:
    """Sort parking receipts, given by date, by what AFAS shows on those dates.

    Matched by date and count only: filed when AFAS holds exactly as many parking
    lines with the manager as there are receipts that day, absent when it holds
    none, and in conflict otherwise. `settled` dates each take one line off first.
    shortcut: the amount is not compared, as the list's amount column for these
    lines has not been seen; compare it once a filed line shows where it is.
    """
    wanted = Counter(receipts)
    held: dict[date, list[FiledLine]] = {}
    for line in lines:
        if line.claim_type is ClaimType.PARKING:
            held.setdefault(line.day, []).append(line)
    for day in settled:
        here = held.get(day, [])
        for i, line in enumerate(here):
            if line.status in STATUS_FILED:
                del here[i]
                break

    filed, absent, conflict = [], [], []
    for day, count in sorted(wanted.items()):
        here = held.get(day, [])
        if not here:
            bucket = absent
        elif len(here) == count and all(line.status in STATUS_FILED for line in here):
            bucket = filed
        else:
            bucket = conflict
        bucket.extend([day] * count)
    return Position(filed, [], absent, conflict, [])

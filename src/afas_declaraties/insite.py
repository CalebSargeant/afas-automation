"""Driving the AFAS InSite declaration forms.

Commute and home use the same verzameldeclaratie form, differing only by page
slug. One row per day: booking date, year, period and a count. Business trips
use a form of their own, one trip per declaration; see :func:`fill_trip`.

Three things about this form drove the design, all established by driving the
real thing:

1. **Period does not follow the date.** A fresh row is prefilled with the
   *current* month regardless of the booking date, so filing August days in
   September silently books them into period 9. Every row therefore sets the
   period explicitly and verifies it.
2. **Every field lives in shadow DOM, and the value lives in a different place
   per component type.** Date and number components hold it on the inner
   ``<input>`` property; ``afas-reference`` holds it on the host's ``value``
   attribute. Reading the wrong one returns ``None`` and looks like an empty
   form.
3. **The window index is a per-page-load counter.** Fields are
   ``Window_<n>_Declaratie_HrZ50_<code>`` and ``<n>`` becomes 1 after the first
   ``Nieuw``, more if any dialog opened first. It is discovered, never assumed.

Nothing is persisted until ``Aanmaken``, and even that only creates a draft
task the employee can still edit or delete. The irreversible step is
"Declaratie insturen" on that task, which lives in :mod:`submit`, behind an
explicit human approval.
"""

from __future__ import annotations

import logging
import operator
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from playwright.sync_api import Page

logger = logging.getLogger(__name__)

TABLE = "Declaratie_HrZ50"
NEW_ROW_BUTTON = "Nieuw"

#: BOTH the row dialog and the page carry a button labelled "Aanmaken", and
#: they do very different things: Window_<n> confirms one row and closes its
#: dialog, Window_0 creates the whole declaration. Selecting either by label
#: means a row confirmation can file a declaration instead. Always address them
#: by id.
ROW_CONFIRM_ID = "Window_{window}_Actions_AntaUpdateCloseWebForm"
CREATE_DRAFT_ID = "Window_0_Actions_AntaUpdateCloseWebForm"

#: Reads every declaration field, using the right accessor for each component.
_READ_ROW_JS = """() => {
  const out = {}; const seen = new Set();
  const walk = (root, d) => {
    if (d > 25) return;
    for (const el of root.querySelectorAll('*')) {
      if (seen.has(el)) continue; seen.add(el);
      if (el.tagName === 'INPUT') {
        const a = el.getAttribute('aria-label');
        if (a) out[a] = el.value;
      }
      if (el.tagName.toLowerCase() === 'afas-reference') {
        const l = el.getAttribute('label');
        if (l) out['ref:' + l] = el.getAttribute('value');
      }
      if (el.shadowRoot) walk(el.shadowRoot, d + 1);
    }
  };
  walk(document, 0);
  return out;
}"""

#: Finds the window index actually in use, rather than assuming Window_1.
_WINDOW_INDEX_JS = """(table) => {
  const found = new Set(); const seen = new Set();
  const re = new RegExp('^Window_(\\\\d+)_' + table + '_');
  const walk = (root, d) => {
    if (d > 25) return;
    for (const el of root.querySelectorAll('*')) {
      if (seen.has(el)) continue; seen.add(el);
      const m = (el.id || '').match(re);
      if (m) found.add(parseInt(m[1], 10));
      if (el.shadowRoot) walk(el.shadowRoot, d + 1);
    }
  };
  walk(document, 0);
  return [...found].sort((a, b) => b - a);
}"""


class InSiteError(RuntimeError):
    """The portal did not behave as the driver expects."""


class NoLeaveHours(InSiteError):
    """AFAS counts no hours for the days, such as a public holiday, so there is nothing to ask."""


class PortalChanged(InSiteError):
    """A control or field could not be found at all.

    Distinct from an ordinary failure because it means the portal moved, and
    the correct response is to stop and alert rather than retry.
    """


@dataclass(frozen=True)
class ClaimLine:
    """One day on a collective declaration."""

    day: date
    quantity: str = "1,00"

    @property
    def dutch_date(self) -> str:
        return self.day.strftime("%d-%m-%Y")

    @property
    def period(self) -> int:
        """AFAS period for this line. Calendar months in this environment,
        confirmed from the period lookup (Januari=1 … Augustus=8)."""
        return self.day.month


def _window_index(page: Page) -> int:
    indices = page.evaluate(_WINDOW_INDEX_JS, TABLE)
    if not indices:
        raise PortalChanged(f"no {TABLE} fields on the page; the form did not open")
    return indices[0]


def read_row(page: Page) -> dict[str, str | None]:
    """Current values of the visible declaration row."""
    return page.evaluate(_READ_ROW_JS)


def add_row(page: Page, *, timeout_ms: int = 20_000) -> int:
    """Click Nieuw and return the window index of the row dialog it opened.

    Each row is entered in a modal dialog. While one is open a screenblocker
    overlay covers the page, so Nieuw cannot be clicked again until the current
    row is confirmed -- which is what :func:`confirm_row` is for.
    """
    try:
        page.get_by_role("button", name=NEW_ROW_BUTTON).first.click(timeout=timeout_ms)
    except Exception as exc:  # noqa: BLE001
        raise PortalChanged(
            f"could not click {NEW_ROW_BUTTON!r}; a row dialog may still be open"
        ) from exc
    page.wait_for_timeout(3_000)
    index = _window_index(page)
    if index == 0:
        raise PortalChanged("Nieuw did not open a row dialog")
    logger.debug("insite: new row dialog opened as Window_%d", index)
    return index


def confirm_row(page: Page, window: int, *, timeout_ms: int = 20_000) -> None:
    """Commit the open row dialog to the grid.

    Addressed by id, never by label: the page-level Aanmaken carries the same
    text and creates the declaration itself.
    """
    button = "#" + ROW_CONFIRM_ID.format(window=window)
    try:
        page.locator(button).first.click(timeout=timeout_ms)
    except Exception as exc:  # noqa: BLE001
        raise PortalChanged(f"could not confirm row via {button}") from exc
    page.wait_for_timeout(3_500)
    logger.debug("insite: row Window_%d committed", window)


def same_quantity(a: str | None, b: str | None) -> bool:
    """One form shows the count as ``1,00`` and another as ``1``. Same count."""
    try:
        return float((a or "").replace(",", ".")) == float((b or "").replace(",", "."))
    except ValueError:
        return False


def set_text_field(
    page: Page,
    window: int,
    code: str,
    value: str,
    *,
    attempts: int = 3,
    same: Callable[[str, str], bool] = operator.eq,
    element: str = "input",
    table: str = TABLE,
) -> None:
    """Set a date/number/text field and confirm the value stuck.

    InSite performs async server round-trips that silently discard a value
    typed a moment earlier. Writing without reading back is how a row ends up
    filed with yesterday's date and no error anywhere.
    """
    selector = f"#Window_{window}_{table}_{code} {element}"
    for attempt in range(attempts):
        try:
            field = page.locator(selector).first
            field.fill(value)
            field.press("Tab")
        except Exception as exc:  # noqa: BLE001
            raise PortalChanged(f"field {code} not fillable at {selector}") from exc
        page.wait_for_timeout(1_500)
        if same(page.locator(selector).first.input_value(), value):
            return
        logger.warning("insite: %s did not retain %r (attempt %d)", code, value, attempt + 1)
    raise InSiteError(f"{code} would not hold the value {value!r} after {attempts} attempts")


def set_reference(
    page: Page, window: int, code: str, value: str, *, attempts: int = 3, table: str = TABLE
) -> None:
    """Set an ``afas-reference`` lookup by picking its menu item.

    The inner combobox cannot be clicked -- an overlay span legitimately
    intercepts pointer events -- so the host component is the click target and
    the choice is made from the menu.

    The menu shows recent picks and the first few rows, not every value. Opening
    it focuses its search box, so a value it does not show is typed there. A menu
    stays in the page once closed, so only an item on screen is the open one's.
    """
    host = f"#Window_{window}_{table}_{code}_typeahead-base"
    item = page.locator(f"afas-menu-item[value='{value}']:visible")
    for attempt in range(attempts):
        try:
            page.locator(host).first.click(timeout=10_000)
            page.wait_for_timeout(1_500)
            if not item.count():
                page.keyboard.type(value)
                page.wait_for_timeout(1_500)
            item.first.click(timeout=10_000)
        except Exception as exc:  # noqa: BLE001
            if attempt == attempts - 1:
                raise PortalChanged(f"could not select {code}={value} via {host}") from exc
            continue
        page.wait_for_timeout(2_500)
        if page.locator(host).first.get_attribute("value") == value:
            return
        logger.warning("insite: %s did not retain %r (attempt %d)", code, value, attempt + 1)
    raise InSiteError(f"{code} would not hold the value {value!r}")


def set_or_verify_quantity(page: Page, window: int, expected: str) -> None:
    """Set the count, or assert it if AFAS owns it.

    On the woon-werk form ``Aantal`` renders disabled: one row is one day's
    travel, both ways, and the value is fixed at 1,00 by the declaration
    profile. Writing to it is impossible and trying is a hard error. Other
    profiles may leave it editable, so adapt rather than assume, and either way
    confirm the number that will actually be filed.
    """
    selector = f"#Window_{window}_{TABLE}_Qu input"
    field = page.locator(selector).first
    try:
        disabled = field.is_disabled(timeout=10_000)
    except Exception as exc:  # noqa: BLE001
        raise PortalChanged(f"quantity field missing at {selector}") from exc

    actual = field.input_value()
    if same_quantity(actual, expected):
        logger.debug("insite: quantity is already %s", actual)
        return
    if disabled:
        raise InSiteError(
            f"AFAS fixed the quantity at {actual!r} but {expected!r} was intended. "
            "Filing this would claim a different amount than the ledger recorded."
        )
    set_text_field(page, window, "Qu", expected, same=same_quantity)


def fill_row(page: Page, window: int, line: ClaimLine) -> dict[str, str | None]:
    """Fill one claim line and return the verified row contents."""
    set_text_field(page, window, "DaTi", line.dutch_date)
    set_or_verify_quantity(page, window, line.quantity)
    # After the date, because the period must override the prefilled default
    # and a later date edit could reset it.
    set_reference(page, window, "PeId", str(line.period))

    row = read_row(page)
    verify_row(row, line)
    logger.info(
        "insite: row ready date=%s period=%s qty=%s", line.dutch_date, line.period, line.quantity
    )
    return row


def verify_row(row: dict[str, str | None], line: ClaimLine) -> None:
    """Assert the form holds exactly what was intended.

    The period check is the one that matters most: it is the difference
    between a claim landing in the right payroll month and silently landing in
    the wrong one, with no error shown anywhere.
    """
    # The claim list now calls this field Boekingsdatum. Unconfirmed: the row dialog label;
    # check it on the next live run and drop the Datum boeking fallback if it is renamed too.
    actual_date = row.get("Boekingsdatum", row.get("Datum boeking"))
    if actual_date != line.dutch_date:
        raise InSiteError(f"date mismatch: form has {actual_date!r}, expected {line.dutch_date!r}")

    actual_period = row.get("ref:Periode")
    if actual_period != str(line.period):
        raise InSiteError(
            f"period mismatch for {line.day}: form has {actual_period!r}, expected "
            f"{line.period!r}. Filing this would book the day into the wrong payroll month."
        )

    actual_year = row.get("Jaar")
    if actual_year != str(line.day.year):
        raise InSiteError(f"year mismatch: form has {actual_year!r}, expected {line.day.year}")

    actual_qty = row.get("Aantal")
    if not same_quantity(actual_qty, line.quantity):
        raise InSiteError(f"quantity mismatch: form has {actual_qty!r}, expected {line.quantity!r}")


# ---------------------------------------------------------------------------
# The business-kilometre form.
#
# One trip per declaration, entered on the page itself (Window_0), and no draft:
# the form's only button, Aanmaken, sends the claim straight to the manager. So
# here Aanmaken is the irreversible click, and it waits for a Slack approval the
# way Declaratie insturen does for the other two. The predefined places (LoFr,
# LoTo), the return switch (KmRt), favourites and attachments are left as the
# form has them; the addresses are typed.
# ---------------------------------------------------------------------------

TRIP_WINDOW = 0
TRIP_DATE, TRIP_TRANSPORT, TRIP_FROM, TRIP_TO = "Date", "ViTr", "KmFr", "KmTo"
TRIP_ROUTE_KM, TRIP_NOTE = "KmCa", "Re"
#: The page's Aanmaken. On this form it files the claim.
SEND_TRIP_ID = CREATE_DRAFT_ID
SEND_TRIP_LABEL = "Aanmaken"
ROUTE_POLLS = 8

#: Text of a control, including what its shadow root renders.
_TEXT_JS = "el => [el, el.shadowRoot].filter(Boolean).map(n => n.textContent || '').join(' ')"


@dataclass(frozen=True)
class TripLine(ClaimLine):
    """One business trip. ``quantity`` is its kilometres, in the form's notation."""

    transport: str = ""
    origin: str = ""
    destination: str = ""
    purpose: str = ""


def _value(page: Page, code: str, element: str = "input", table: str = TABLE) -> str:
    selector = f"#Window_{TRIP_WINDOW}_{table}_{code} {element}"
    try:
        return page.locator(selector).first.input_value(timeout=10_000)
    except Exception as exc:  # noqa: BLE001
        raise PortalChanged(f"field {code} not readable at {selector}") from exc


def read_trip(page: Page) -> dict[str, str | None]:
    """What the business-kilometre form holds, field by field."""
    host = f"#Window_{TRIP_WINDOW}_{TABLE}_{TRIP_TRANSPORT}_typeahead-base"
    return {
        "date": _value(page, TRIP_DATE),
        "transport": page.locator(host).first.get_attribute("value"),
        "from": _value(page, TRIP_FROM),
        "to": _value(page, TRIP_TO),
        "km": _value(page, "Qu"),
        "purpose": _value(page, TRIP_NOTE, "textarea"),
    }


def verify_trip(row: dict[str, str | None], line: TripLine) -> None:
    """Assert the form holds exactly the approved trip. The kilometres are the money."""
    expected = {
        "date": line.dutch_date,
        "transport": line.transport,
        "from": line.origin,
        "to": line.destination,
        "purpose": line.purpose,
    }
    for name, want in expected.items():
        if row.get(name) != want:
            raise InSiteError(
                f"trip {name} mismatch: form has {row.get(name)!r}, expected {want!r}"
            )
    if not same_quantity(row.get("km"), line.quantity):
        raise InSiteError(
            f"trip km mismatch: form has {row.get('km')!r}, expected {line.quantity!r}. "
            "Filing this would claim another distance than the one approved."
        )


def _route(page: Page) -> str | None:
    try:
        return _value(page, TRIP_ROUTE_KM)
    except PortalChanged:
        logger.warning("insite: the route distance is not readable")
        return None


def _route_km(page: Page, before: str | None) -> str:
    """AFAS's distance for the route, once it has worked it out. Shown, never filed.

    Waited for because working it out also rewrites Aantal, which is set after it.
    """
    last = before
    for _ in range(ROUTE_POLLS):
        page.wait_for_timeout(1_500)
        now = _route(page)
        if now is None or (now != before and now == last):
            return now or ""
        last = now
    return last or ""


def _send_button(page: Page):
    """Aanmaken, by id, and it must say so: on this form it files the claim."""
    button = page.locator("#" + SEND_TRIP_ID)
    try:
        count = button.count()
        text = button.first.evaluate(_TEXT_JS) if count == 1 else ""
    except Exception as exc:  # noqa: BLE001
        raise PortalChanged(f"could not read #{SEND_TRIP_ID}") from exc
    if count != 1 or SEND_TRIP_LABEL not in text.split():
        raise PortalChanged(
            f"expected one {SEND_TRIP_LABEL!r} at #{SEND_TRIP_ID}, found {count} "
            f"reading {' '.join(text.split())[:40]!r}. Refusing to click."
        )
    return button.first


def fill_trip(page: Page, url: str, line: TripLine, *, dry_run: bool = True) -> str:
    """Enter one trip and check every field. Returns AFAS's route distance, for the card.

    With ``dry_run=False`` it clicks Aanmaken, which files the claim with the
    manager. This form has no draft and no undo, so that needs an approval.
    """
    page.goto(url, wait_until="domcontentloaded", timeout=90_000)
    page.wait_for_timeout(5_000)
    set_text_field(page, TRIP_WINDOW, TRIP_DATE, line.dutch_date)
    set_reference(page, TRIP_WINDOW, TRIP_TRANSPORT, line.transport)
    before = _route(page)
    set_text_field(page, TRIP_WINDOW, TRIP_FROM, line.origin)
    set_text_field(page, TRIP_WINDOW, TRIP_TO, line.destination)
    route = _route_km(page, before)
    # After the route: working it out fills Aantal by itself, rounded up.
    set_or_verify_quantity(page, TRIP_WINDOW, line.quantity)
    set_text_field(page, TRIP_WINDOW, TRIP_NOTE, line.purpose, element="textarea")
    page.wait_for_timeout(1_500)
    verify_trip(read_trip(page), line)
    button = _send_button(page)
    logger.info(
        "insite: trip ready date=%s km=%s route=%s", line.dutch_date, line.quantity, route or "?"
    )
    if dry_run:
        logger.info("insite: DRY RUN -- trip entered and checked, %s not clicked", SEND_TRIP_LABEL)
        return route
    button.click()
    page.wait_for_timeout(6_000)
    logger.info("insite: trip sent to the manager")
    return route


# ---------------------------------------------------------------------------
# Leave request form. One request per form on Window_0, and Aanmaken sends it to
# the manager with no draft, like the trip form. AFAS works out the hours from
# the roster, so the card shows its number and filing refuses any other.
# ---------------------------------------------------------------------------

LEAVE_TABLE = "T001_HrAlm"
LEAVE_BEGIN, LEAVE_END, LEAVE_HOURS, LEAVE_BALANCE = "DateBegin", "DateEnd", "Dura", "ShowSaldo"
LEAVE_PARTIAL, LEAVE_TYPE, LEAVE_REASON = "LeDt", "ViAt", "ViLr"
#: Type verlof and Reden verlof of a holiday, and the word both lookups must show.
VACATION, VACATION_LABEL = "V", "Vakantie"
HOURS_POLLS = 8

#: Text and input values under a control, through every open shadow root.
_DEEP_TEXT_JS = """el => {
  const out = [];
  const walk = n => {
    if (n.shadowRoot) walk(n.shadowRoot);
    for (const c of n.childNodes) {
      if (c.nodeType === 3) out.push(c.textContent);
      else if (c.nodeType === 1) { if (c.tagName === 'INPUT') out.push(c.value); walk(c); }
    }
  };
  walk(el);
  return out.join(' ');
}"""


def _leave_hours(page: Page) -> str:
    """AFAS's hours for the dates, once its round trip has settled on a number."""
    last = None
    for _ in range(HOURS_POLLS):
        page.wait_for_timeout(1_500)
        now = _value(page, LEAVE_HOURS, table=LEAVE_TABLE)
        if now and now == last:
            return now
        last = now
    raise InSiteError(f"the leave hours never settled, last read {last!r}")


def fill_leave(page: Page, url: str, first: date, last: date) -> tuple[str, str]:
    """Enter a whole-day holiday from ``first`` to ``last`` and check it. Never clicks.

    Returns AFAS's hours for it and the balance the form shows. :func:`send_leave`
    files it, on the page this leaves behind.
    """
    page.goto(url, wait_until="domcontentloaded", timeout=90_000)
    page.wait_for_timeout(5_000)
    partial = f"input#Window_{TRIP_WINDOW}_{LEAVE_TABLE}_{LEAVE_PARTIAL}"
    try:
        part_day = page.locator(partial).first.is_checked(timeout=10_000)
    except Exception as exc:  # noqa: BLE001
        raise PortalChanged(f"the part-day switch is not readable at {partial}") from exc
    if part_day:
        raise InSiteError("the leave form opened as a part-day request")

    begin, end = first.strftime("%d-%m-%Y"), last.strftime("%d-%m-%Y")
    set_text_field(page, TRIP_WINDOW, LEAVE_BEGIN, begin, table=LEAVE_TABLE)
    set_text_field(page, TRIP_WINDOW, LEAVE_END, end, table=LEAVE_TABLE)
    set_reference(page, TRIP_WINDOW, LEAVE_TYPE, VACATION, table=LEAVE_TABLE)
    set_reference(page, TRIP_WINDOW, LEAVE_REASON, VACATION, table=LEAVE_TABLE)
    hours = _leave_hours(page)

    held = (
        _value(page, LEAVE_BEGIN, table=LEAVE_TABLE),
        _value(page, LEAVE_END, table=LEAVE_TABLE),
    )
    if held != (begin, end):
        raise InSiteError(f"leave dates mismatch: form has {held}, expected {(begin, end)}")
    for code in (LEAVE_TYPE, LEAVE_REASON):
        host = page.locator(f"#Window_{TRIP_WINDOW}_{LEAVE_TABLE}_{code}_typeahead-base").first
        shown = " ".join(host.evaluate(_DEEP_TEXT_JS).split())
        if VACATION_LABEL not in shown:
            raise PortalChanged(f"{code}={VACATION} shows {shown[:40]!r}, not {VACATION_LABEL!r}")
    if not any(ch in "123456789" for ch in hours):
        raise NoLeaveHours(f"AFAS counts {hours!r} hours for {begin} to {end}")
    try:
        balance = _value(page, LEAVE_BALANCE, table=LEAVE_TABLE)
    except PortalChanged:
        logger.warning("insite: the leave balance is not readable")
        balance = ""
    _send_button(page)
    logger.info("insite: leave ready %s to %s hours=%s", begin, end, hours)
    return hours, balance


def send_leave(page: Page) -> bool:
    """Click Aanmaken on the form :func:`fill_leave` filled. True if the form closed.

    This sends the request to the manager. A form still open afterwards most
    likely shows why AFAS refused it.
    """
    _send_button(page).click()
    page.wait_for_timeout(6_000)
    closed = page.locator("#" + SEND_TRIP_ID).count() == 0
    logger.info("insite: leave request sent, form %s", "closed" if closed else "still open")
    return closed


# ---------------------------------------------------------------------------
# Receipt forms (parking). Same shape as the business-kilometre form: one claim
# per declaration on Window_0, and Aanmaken files it with no draft. The photo
# goes in through the file input inside the form's file component.
# ---------------------------------------------------------------------------

RECEIPT_DATE, RECEIPT_AMOUNT, RECEIPT_NOTE = "Date", "CoAm", "Re"
RECEIPT_FILES = f"#Window_{TRIP_WINDOW}_{TABLE}_MultiFile_search"
# The component ignores files set on its inputs; only its own chooser uploads. A
# transparent input covers the drop zone and opens that chooser when clicked.
CHOOSE_FILES = f"{RECEIPT_FILES} input[type=file]"
# A phone photo goes up over the VPN before the form lists it.
UPLOAD_POLLS = 30


@dataclass(frozen=True)
class ReceiptLine(ClaimLine):
    """One receipt. ``quantity`` is its total in euro, in the form's notation."""

    note: str = ""
    file_name: str = ""
    file_data: bytes = b""
    mime_type: str = "image/jpeg"


def read_receipt(page: Page) -> dict[str, str]:
    return {
        "date": _value(page, RECEIPT_DATE),
        "amount": _value(page, RECEIPT_AMOUNT),
        "note": _value(page, RECEIPT_NOTE, "textarea"),
    }


def verify_receipt(row: dict[str, str], line: ReceiptLine) -> None:
    """Assert the form holds exactly the approved receipt. The amount is the money."""
    if row.get("date") != line.dutch_date:
        raise InSiteError(f"receipt date mismatch: form has {row.get('date')!r}")
    if row.get("note") != line.note:
        raise InSiteError("receipt note mismatch: the form holds another Toelichting")
    if not same_quantity(row.get("amount"), line.quantity):
        raise InSiteError(
            f"receipt amount mismatch: form has {row.get('amount')!r}, expected "
            f"{line.quantity!r}. Filing this would claim another amount than the one approved."
        )


# Through open shadow roots: the text of every file component, visible alerts, file
# inputs, and the page's text nodes, so an upload is seen wherever the form lists it.
_FILE_WIDGET_JS = r"""
() => {
  const out = {widgets: {}, alerts: [], inputs: [], texts: []};
  const text = n => {
    let t = '';
    for (const c of n.childNodes) t += c.nodeType === 3 ? c.textContent : text(c);
    return n.shadowRoot ? t + ' ' + text(n.shadowRoot) : t;
  };
  const clean = t => t.replace(/\s+/g, ' ').trim().slice(0, 300);
  (function walk(root) {
    for (const el of root.querySelectorAll('*')) {
      // An alert naming the file is not the file attached.
      if (!el.closest('[role="alert"]')) {
        for (const c of el.childNodes) {
          const t = c.nodeType === 3 ? clean(c.textContent) : '';
          if (t && out.texts.length < 5000) out.texts.push(t.slice(0, 120));
        }
      }
      const id = el.id || '';
      if (/File/.test(id)) out.widgets[id] = clean(text(el));
      if (el.type === 'file') {
        out.inputs.push([id, el.accept, el.getAttribute('capture'), el.multiple].join('|'));
      }
      if (el.getAttribute('role') === 'alert' && el.offsetParent) {
        const t = clean(text(el));
        if (t) out.alerts.push(t);
      }
      if (el.shadowRoot) walk(el.shadowRoot);
    }
  })(document);
  return out;
}
"""


def _shows_file(page: Page, file_name: str, before: dict) -> bool:
    """The page shows the name, or its start where the form cuts a long name
    short, more often than before the upload."""
    stem = file_name.rsplit(".", 1)[0]
    wanted = stem[:12] if len(stem) >= 8 else file_name
    now = page.evaluate(_FILE_WIDGET_JS)["texts"]
    return sum(wanted in t for t in now) > sum(wanted in t for t in before["texts"])


def _attach(page: Page, line: ReceiptLine) -> None:
    """Upload the photo and wait until the form shows it by name."""
    before = page.evaluate(_FILE_WIDGET_JS)
    try:
        with page.expect_file_chooser(timeout=10_000) as chooser:
            page.locator(CHOOSE_FILES).filter(visible=True).first.click()
        chooser.value.set_files(
            {"name": line.file_name, "mimeType": line.mime_type, "buffer": line.file_data}
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("insite: file components %s", before)
        raise PortalChanged(
            f"could not attach the photo through {CHOOSE_FILES!r} in {RECEIPT_FILES}"
        ) from exc
    for _ in range(UPLOAD_POLLS):
        page.wait_for_timeout(1_500)
        if _shows_file(page, line.file_name, before):
            return
    after = page.evaluate(_FILE_WIDGET_JS)
    seen = set(before.pop("texts"))
    added = [t[:60] for t in after.pop("texts") if t not in seen][:20]
    logger.warning("insite: file components before %s, after %s, new text %s", before, after, added)
    raise PortalChanged(
        f"the form does not show the attached file {line.file_name!r} "
        f"({len(line.file_data)} bytes), see the log for what the form shows"
    )


def fill_receipt(page: Page, url: str, line: ReceiptLine, *, dry_run: bool = True) -> None:
    """Enter one receipt with its photo and check every field.

    With ``dry_run=False`` it clicks Aanmaken, which files the claim with the
    manager. This form has no draft and no undo, so that needs an approval.
    """
    page.goto(url, wait_until="domcontentloaded", timeout=90_000)
    page.wait_for_timeout(5_000)
    set_text_field(page, TRIP_WINDOW, RECEIPT_DATE, line.dutch_date)
    set_text_field(page, TRIP_WINDOW, RECEIPT_AMOUNT, line.quantity, same=same_quantity)
    set_text_field(page, TRIP_WINDOW, RECEIPT_NOTE, line.note, element="textarea")
    _attach(page, line)
    verify_receipt(read_receipt(page), line)
    button = _send_button(page)
    logger.info("insite: receipt ready date=%s amount=%s", line.dutch_date, line.quantity)
    if dry_run:
        logger.info(
            "insite: DRY RUN -- receipt entered and checked, %s not clicked", SEND_TRIP_LABEL
        )
        return
    button.click()
    page.wait_for_timeout(6_000)
    logger.info("insite: receipt sent to the manager")


def create_draft(page: Page, *, dry_run: bool = True) -> bool:
    """Click Aanmaken, creating a reversible draft task.

    This is not the submission. It produces a "Declaratie voorbereiden" task in
    the employee's own list, which can still be amended (Aanpassen) or deleted
    (Verwijderen). Returns True if the click happened.
    """
    if dry_run:
        logger.info("insite: DRY RUN -- not creating the declaration")
        return False
    button = "#" + CREATE_DRAFT_ID
    try:
        page.locator(button).first.click(timeout=20_000)
    except Exception as exc:  # noqa: BLE001
        raise PortalChanged(f"could not create the declaration via {button}") from exc
    page.wait_for_timeout(5_000)
    logger.info("insite: draft declaration created")
    return True


# ---------------------------------------------------------------------------
# Workflow actions on a "Declaratie voorbereiden" task.
#
# These render as banner links, `a.webBanner-banneritem`, whose ids are
# `P_R_W_<32-hex>_BannerItemLink_<n>`. Selecting one by id is NOT safe here,
# for two reasons that compound:
#
#   Declaratie insturen  ->  P_R_W_<webpart A>_BannerItemLink_0
#   Verwijderen          ->  P_R_W_<webpart B>_BannerItemLink_0
#   Aanpassen            ->  P_R_W_<webpart B>_BannerItemLink_1
#
# The hex is a per-tenant webpart id, so it is not portable, and the trailing
# index is ambiguous across webparts -- "_BannerItemLink_0" is both "file the
# declaration" and "delete the draft". Matching on the visible label is the
# safer discriminator, which is the exact inverse of the Aanmaken buttons above
# where the labels collide and the ids are unique. Neither rule generalises;
# each control needs whichever attribute is actually unique.
# ---------------------------------------------------------------------------

BANNER_LINK = "a.webBanner-banneritem"
ACTION_SUBMIT = "Declaratie insturen"
ACTION_DELETE = "Verwijderen"

TASK_LABEL = "Declaratie voorbereiden"


class AmbiguousAction(InSiteError):
    """More than one control matched, or none did.

    Never resolved by picking the first: the neighbouring control deletes the
    draft.
    """


def find_workflow_action(page: Page, label: str):
    """Return the single banner link whose label is exactly ``label``."""
    matches = []
    for link in page.query_selector_all(BANNER_LINK):
        try:
            if not link.is_visible():
                continue
            if (link.inner_text() or "").strip() == label:
                matches.append(link)
        except Exception:  # noqa: BLE001 - detached mid-scan
            continue
    if len(matches) != 1:
        raise AmbiguousAction(
            f"expected exactly one {label!r} action, found {len(matches)}. "
            "Refusing to guess: the adjacent control deletes the draft."
        )
    return matches[0]


def available_actions(page: Page) -> list[str]:
    """Labels of every workflow action on the current task, for logging."""
    out = []
    for link in page.query_selector_all(BANNER_LINK):
        try:
            if link.is_visible():
                text = (link.inner_text() or "").strip()
                if text:
                    out.append(text)
        except Exception:  # noqa: BLE001
            continue
    return out


def open_task_for(page: Page, home_url: str, slug: str, *, timeout_ms: int = 90_000) -> None:
    """Open the single "Declaratie voorbereiden" task whose form matches ``slug``.

    Task pages are not directly addressable -- navigating to their ``?SbId=``
    URL returns "pagina niet gevonden" -- so each candidate has to be opened
    from the start page and identified by where it lands.

    The task list gives no period, only "Verzameldeclaratie <name>", so two
    open drafts of the same claim type are indistinguishable from here. That is
    refused rather than guessed: filing the wrong month is not recoverable.
    """

    # The label also matches hidden nodes (templates, collapsed panels), so the
    # list must be filtered to what a user could actually click -- otherwise
    # nth() lands on an invisible element and the click times out.
    def open_nth(i: int) -> bool:
        page.goto(home_url, wait_until="domcontentloaded", timeout=timeout_ms)
        page.wait_for_timeout(7_000)
        tasks = page.get_by_text(TASK_LABEL, exact=False).filter(visible=True)
        if i >= tasks.count():
            return False
        tasks.nth(i).click()
        page.wait_for_timeout(8_000)
        return True

    matched = 0
    index = 0
    while open_nth(index):
        if slug in page.url:
            matched += 1
        index += 1

    if matched == 0:
        raise AmbiguousAction(f"no {TASK_LABEL!r} task leads to a {slug!r} declaration")
    if matched > 1:
        raise AmbiguousAction(
            f"{matched} open {slug!r} drafts and no way to tell them apart from the "
            "task list. Refusing to guess which period to file."
        )

    for i in range(index):
        if open_nth(i) and slug in page.url:
            return
    raise AmbiguousAction(f"the {slug!r} task disappeared while re-opening it")


def submit_declaration(page: Page, *, dry_run: bool = True) -> bool:
    """File the open declaration with the manager. IRREVERSIBLE when live.

    There is deliberately no line-count assertion here: the task page shows
    workflow metadata and the action links, not the claim lines, so any such
    check would either always fail or be checking a coincidence. Content is
    verified where the content actually is: the caller compares the claim list
    in :mod:`readback` before and after this. True means the click happened, and
    only that list says whether it landed.
    """
    action = find_workflow_action(page, ACTION_SUBMIT)

    if dry_run:
        logger.info(
            "insite: DRY RUN -- %r located and not clicked (actions present: %s)",
            ACTION_SUBMIT,
            ", ".join(available_actions(page)),
        )
        return False

    action.click()
    page.wait_for_timeout(6_000)
    logger.info("insite: declaration submitted")
    return True

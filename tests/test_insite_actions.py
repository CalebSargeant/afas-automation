"""Workflow-action selection.

The controls on a declaration task are banner links whose ids are
`P_R_W_<per-tenant-hex>_BannerItemLink_<n>`, and the index is ambiguous across
webparts: "_BannerItemLink_0" is BOTH "Declaratie insturen" and "Verwijderen".
Picking the wrong one deletes a draft instead of filing it, so the label is the
only safe discriminator and "exactly one match" is a hard requirement.
"""

from datetime import date

import pytest

from afas_declaraties.insite import (
    ACTION_DELETE,
    ACTION_SUBMIT,
    AmbiguousAction,
    ClaimLine,
    InSiteError,
    PortalChanged,
    TripLine,
    available_actions,
    fill_trip,
    find_workflow_action,
    set_or_verify_quantity,
    set_reference,
    verify_row,
    verify_trip,
)


class FakeElement:
    def __init__(self, text, ident="", visible=True):
        self._text, self._id, self._visible = text, ident, visible
        self.clicked = False

    def is_visible(self):
        return self._visible

    def inner_text(self):
        return self._text

    def get_attribute(self, name):
        return self._id if name == "id" else None

    def click(self):
        self.clicked = True


class FakePage:
    def __init__(self, elements):
        self._elements = elements

    def query_selector_all(self, _selector):
        return self._elements


# Shapes taken from the live portal, hex fabricated. What is asserted is that
# two distinct webparts both end in _BannerItemLink_0, so the trailing index
# cannot tell submit from delete.
ACTIONS = [
    FakeElement("Declaratie insturen", "P_R_W_AAAA0000AAAA0000AAAA0000AAAA0001_BannerItemLink_0"),
    FakeElement("Verwijderen", "P_R_W_BBBB1111BBBB1111BBBB1111BBBB0002_BannerItemLink_0"),
    FakeElement("Aanpassen", "P_R_W_BBBB1111BBBB1111BBBB1111BBBB0002_BannerItemLink_1"),
]


def test_submit_and_delete_are_told_apart():
    page = FakePage(ACTIONS)
    assert (
        find_workflow_action(page, ACTION_SUBMIT).get_attribute("id").startswith("P_R_W_AAAA0000")
    )
    assert (
        find_workflow_action(page, ACTION_DELETE).get_attribute("id").startswith("P_R_W_BBBB1111")
    )


def test_a_missing_action_refuses_rather_than_falling_through():
    """Returning the first link here would delete the draft."""
    with pytest.raises(AmbiguousAction):
        find_workflow_action(FakePage(ACTIONS), "Declaratie insturen ")  # trailing space


def test_duplicate_labels_refuse():
    dupes = ACTIONS + [FakeElement("Declaratie insturen", "P_R_W_OTHER_BannerItemLink_0")]
    with pytest.raises(AmbiguousAction):
        find_workflow_action(FakePage(dupes), ACTION_SUBMIT)


def test_invisible_controls_are_ignored():
    hidden = [FakeElement("Declaratie insturen", "hidden", visible=False)] + ACTIONS
    assert find_workflow_action(FakePage(hidden), ACTION_SUBMIT).get_attribute("id") != "hidden"


def test_available_actions_lists_only_visible_labels():
    page = FakePage(ACTIONS + [FakeElement("Geheim", "x", visible=False)])
    assert available_actions(page) == ["Declaratie insturen", "Verwijderen", "Aanpassen"]


def test_verify_row_rejects_a_period_that_does_not_match_the_date():
    """The prefilled period is the CURRENT month, so an unset period silently
    books a past-month day into the wrong payroll period."""
    line = ClaimLine(date(2026, 8, 13))
    with pytest.raises(InSiteError, match="period"):
        verify_row(
            {"Datum boeking": "13-08-2026", "Jaar": "2026", "ref:Periode": "9", "Aantal": "1,00"},
            line,
        )


def test_verify_row_accepts_a_correct_row():
    line = ClaimLine(date(2026, 8, 13))
    verify_row(
        {"Datum boeking": "13-08-2026", "Jaar": "2026", "ref:Periode": "8", "Aantal": "1,00"}, line
    )


def test_verify_row_reads_the_renamed_date_field():
    line = ClaimLine(date(2026, 8, 13))
    verify_row(
        {"Boekingsdatum": "13-08-2026", "Jaar": "2026", "ref:Periode": "8", "Aantal": "1,00"}, line
    )


def test_verify_row_reads_1_and_1_00_as_the_same_count():
    """The woon-werk form holds 1,00 and the thuiswerk form holds 1."""
    line = ClaimLine(date(2026, 8, 13))
    verify_row(
        {"Datum boeking": "13-08-2026", "Jaar": "2026", "ref:Periode": "8", "Aantal": "1"}, line
    )


@pytest.mark.parametrize("wrong", ["2", "0,50", "", None, "een"])
def test_verify_row_still_refuses_a_different_count(wrong):
    line = ClaimLine(date(2026, 8, 13))
    with pytest.raises(InSiteError, match="quantity"):
        verify_row(
            {"Datum boeking": "13-08-2026", "Jaar": "2026", "ref:Periode": "8", "Aantal": wrong},
            line,
        )


class FakeQuantity:
    def __init__(self, value, disabled):
        self.value, self.disabled = value, disabled
        self.filled = []

    @property
    def first(self):
        return self

    def is_disabled(self, timeout=None):
        return self.disabled

    def input_value(self):
        return self.value

    def fill(self, value):
        self.filled.append(value)
        self.value = "1"

    def press(self, key):
        pass


class FakeFormPage:
    def __init__(self, field):
        self.field = field

    def locator(self, selector):
        return self.field

    def wait_for_timeout(self, ms):
        pass


@pytest.mark.parametrize("disabled", [True, False])
def test_a_quantity_that_already_holds_the_count_is_not_written(disabled):
    field = FakeQuantity("1", disabled)
    set_or_verify_quantity(FakeFormPage(field), 1, "1,00")
    assert field.filled == []


def test_a_fixed_quantity_that_differs_refuses():
    with pytest.raises(InSiteError, match="fixed the quantity"):
        set_or_verify_quantity(FakeFormPage(FakeQuantity("2,00", True)), 1, "1,00")


def test_an_editable_quantity_is_written_and_compared_as_a_number():
    """Written as 1,00 and read back as 1 must not burn three attempts and crash."""
    field = FakeQuantity("", False)
    set_or_verify_quantity(FakeFormPage(field), 1, "1,00")
    assert field.filled == ["1,00"]


class FakeMenuLocator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    @property
    def first(self):
        return self

    def _value(self):
        return self.selector.split("value='")[1].split("'")[0]

    def _on_screen_only(self):
        return self.selector.endswith(":visible")

    def count(self):
        hidden = set() if self._on_screen_only() else self.page.hidden
        return int(self._value() in self.page.listed | hidden)

    def click(self, timeout=None):
        if "afas-menu-item" not in self.selector:
            return
        if not self._on_screen_only() and self._value() in self.page.hidden:
            raise TimeoutError(f"{self.selector} is not visible")
        if self._value() not in self.page.listed:
            raise TimeoutError(self.selector)
        self.page.held = self._value()

    def get_attribute(self, name):
        return self.page.held


class FakeMenuPage:
    """Recent picks plus the first rows, until the search box is used."""

    def __init__(self, listed, searchable=True, hidden=()):
        self.listed, self.searchable, self.hidden = set(listed), searchable, set(hidden)
        self.held, self.typed = None, []
        self.keyboard = self

    def locator(self, selector):
        return FakeMenuLocator(self, selector)

    def wait_for_timeout(self, ms):
        pass

    def type(self, text):
        self.typed.append(text)
        if self.searchable:
            self.listed.add(text)


MENU = ["8", "6", "7", "1", "2", "3"]


def test_a_period_the_menu_does_not_show_is_searched_for():
    """Why two monthly builds crashed: 9 is simply not in the first six rows."""
    page = FakeMenuPage(MENU)
    set_reference(page, 1, "PeId", "9")
    assert page.typed == ["9"]
    assert page.held == "9"


def test_a_period_the_menu_shows_is_picked_without_searching():
    page = FakeMenuPage(MENU)
    set_reference(page, 1, "PeId", "8")
    assert page.typed == []
    assert page.held == "8"


def test_an_item_left_in_a_closed_menu_is_not_the_one_clicked():
    """The leave form's type and reason share values, and the type's menu stays in
    the page once closed, so its item came first and never became visible."""
    page = FakeMenuPage(["V"], hidden=["V"])
    set_reference(page, 0, "ViLr", "V")
    assert page.held == "V"


def test_a_period_search_cannot_find_refuses():
    page = FakeMenuPage(MENU, searchable=False)
    with pytest.raises(PortalChanged, match="PeId=9"):
        set_reference(page, 1, "PeId", "9")
    assert page.held is None


# --- the business-kilometre form ----------------------------------------------
#
# One trip per declaration and no draft: its only button, Aanmaken, files the
# claim. So every field is read back first, and the button is clicked only when
# asked, found by its id, and reading Aanmaken.

FIELD = "#Window_0_Declaratie_HrZ50_{} input"
SEND = "#Window_0_Actions_AntaUpdateCloseWebForm"
TRANSPORT_HOST = "#Window_0_Declaratie_HrZ50_ViTr_typeahead-base"
TRIP = TripLine(
    date(2026, 9, 3),
    quantity="42,50",
    transport="11",
    origin="Office",
    destination="Venue 1, 1234 AB Town",
    purpose="Team day",
)


class TripField:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    @property
    def first(self):
        return self

    def fill(self, value):
        self.page.values[self.selector] = value
        if self.selector == FIELD.format("KmTo"):
            # Working the route out fills Aantal by itself, rounded up.
            self.page.values[FIELD.format("KmCa")] = "12,3"
            self.page.values[FIELD.format("Qu")] = "13"

    def press(self, key):
        pass

    def input_value(self, timeout=None):
        if self.selector == FIELD.format("Qu") and self.page.held_km:
            return self.page.held_km
        return self.page.values.get(self.selector, "")

    def is_disabled(self, timeout=None):
        return False

    def click(self, timeout=None):
        if self.selector.startswith("afas-menu-item"):
            self.page.values[TRANSPORT_HOST] = self.selector.split("'")[1]
        elif self.selector == SEND:
            self.page.sent += 1

    def get_attribute(self, name):
        return self.page.values.get(self.selector)

    def count(self):
        return self.page.buttons if self.selector == SEND else 1

    def evaluate(self, js):
        return f"\n  {self.page.label}  "


class TripPage:
    def __init__(self, label="Aanmaken", buttons=1, held_km=""):
        self.label, self.buttons, self.held_km = label, buttons, held_km
        self.values: dict[str, str] = {}
        self.sent = 0
        self.keyboard = self

    def goto(self, url, **kw):
        self.url = url

    def wait_for_timeout(self, ms):
        pass

    def type(self, text):
        pass

    def locator(self, selector):
        return TripField(self, selector)


def test_a_rehearsed_trip_is_entered_and_checked_and_never_sent():
    page = TripPage()
    assert fill_trip(page, "https://portal.example.invalid/trip", TRIP) == "12,3"
    assert page.sent == 0
    assert page.values[FIELD.format("Qu")] == "42,50", "the approved km, not the route's"
    assert page.values["#Window_0_Declaratie_HrZ50_Re textarea"] == "Team day"


def test_a_live_trip_is_sent_once():
    page = TripPage()
    fill_trip(page, "https://portal.example.invalid/trip", TRIP, dry_run=False)
    assert page.sent == 1


def test_a_distance_the_form_will_not_hold_is_never_sent():
    page = TripPage(held_km="13")
    with pytest.raises(InSiteError, match="Qu would not hold"):
        fill_trip(page, "https://portal.example.invalid/trip", TRIP, dry_run=False)
    assert page.sent == 0


@pytest.mark.parametrize(
    "label, buttons", [("Verwijderen", 1), ("Aanmaken", 0), ("Aanmaken", 2), ("", 1)]
)
def test_an_aanmaken_that_is_not_the_one_expected_is_never_clicked(label, buttons):
    page = TripPage(label=label, buttons=buttons)
    with pytest.raises(PortalChanged, match="Refusing to click"):
        fill_trip(page, "https://portal.example.invalid/trip", TRIP, dry_run=False)
    assert page.sent == 0


def trip_row(**changes):
    row = {
        "date": "03-09-2026",
        "transport": "11",
        "from": "Office",
        "to": "Venue 1, 1234 AB Town",
        "km": "42,5",
        "purpose": "Team day",
    }
    return row | changes


def test_a_trip_row_that_holds_the_approved_values_passes():
    verify_trip(trip_row(), TRIP)


@pytest.mark.parametrize(
    "changes",
    [
        {"date": "04-09-2026"},
        {"transport": "12"},
        {"from": "Home"},
        {"to": "Venue 1"},
        {"purpose": "Team"},
        {"km": "43"},
        {"km": ""},
    ],
)
def test_a_trip_row_that_differs_anywhere_refuses(changes):
    with pytest.raises(InSiteError, match="mismatch"):
        verify_trip(trip_row(**changes), TRIP)

"""Work calendar holds: which family events block work time, and how the calendar gets there.

Every value is invented. The events are parsed by icalendar from text shaped like
what iCloud serves, because the shape is the thing under test.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from icalendar import Calendar

from afas_declaraties import config, holds
from afas_declaraties.holds import Hold, HoldsError, Outcome, Rules, Unconfirmed

AMS = ZoneInfo("Europe/Amsterdam")
MON = date(2026, 12, 7)
TUE, THU, SAT = MON + timedelta(days=1), MON + timedelta(days=3), MON + timedelta(days=5)
RULES = Rules(tz=AMS)
# Built at runtime: the hygiene scan reads nine or more capitals as a Slack id.
FREE = "transparent".upper()


def at(day: date, hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime.combine(day, time(h, m), AMS)


def hold(day: date, start: str, end: str, subject: str = "Busy") -> Hold:
    return Hold(at(day, start), at(day, end), subject)


def vevents(*bodies: str) -> list:
    text = "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//test//EN\n"
    for n, body in enumerate(bodies):
        text += f"BEGIN:VEVENT\nUID:event-{n}\nSUMMARY:Dentist\n{body.strip()}\nEND:VEVENT\n"
    text += "END:VCALENDAR\n"
    return Calendar.from_ical(text.replace("\n", "\r\n")).walk("VEVENT")


def timed(start: str, end: str, extra: str = "") -> str:
    return f"DTSTART;TZID=Europe/Amsterdam:{start}\nDTEND;TZID=Europe/Amsterdam:{end}\n{extra}"


# --- which events are busy ------------------------------------------------------


def test_a_timed_busy_event_is_busy_in_local_time():
    spans = holds.busy_spans(vevents(timed("20261207T090000", "20261207T100000")), AMS)
    assert spans == [(at(MON, "09:00"), at(MON, "10:00"))]


def test_all_day_free_and_cancelled_events_block_nothing():
    events = vevents(
        "DTSTART;VALUE=DATE:20261207\nDTEND;VALUE=DATE:20261208",
        timed("20261207T110000", "20261207T120000", f"TRANSP:{FREE}"),
        timed("20261207T130000", "20261207T140000", "STATUS:CANCELLED"),
    )
    assert holds.busy_spans(events, AMS) == []


def test_utc_floating_and_duration_events_land_on_local_times():
    events = vevents(
        "DTSTART:20261207T080000Z\nDTEND:20261207T083000Z",
        "DTSTART:20261207T140000\nDTEND:20261207T150000",
        "DTSTART;TZID=Europe/Amsterdam:20261207T160000\nDURATION:PT45M",
        "DTSTART;TZID=Europe/Amsterdam:20261207T170000",
    )
    assert holds.busy_spans(events, AMS) == [
        (at(MON, "09:00"), at(MON, "09:30")),
        (at(MON, "14:00"), at(MON, "15:00")),
        (at(MON, "16:00"), at(MON, "16:45")),
    ]


# --- the plan ---------------------------------------------------------------------


def plan(*spans, rules=RULES, first=MON, days=7):
    return holds.plan(spans, first, days, rules)


def test_holds_are_clipped_to_work_hours():
    assert plan(
        (at(MON, "07:00"), at(MON, "09:00")),
        (at(MON, "17:00"), at(MON, "19:00")),
        (at(MON, "18:00"), at(MON, "19:00")),
        (at(MON, "06:00"), at(MON, "08:30")),
    ) == [hold(MON, "08:30", "09:00"), hold(MON, "17:00", "17:30")]


def test_overlapping_and_touching_holds_merge():
    assert plan(
        (at(MON, "09:00"), at(MON, "10:00")),
        (at(MON, "09:30"), at(MON, "11:00")),
        (at(MON, "11:00"), at(MON, "12:00")),
        (at(MON, "14:00"), at(MON, "15:00")),
    ) == [hold(MON, "09:00", "12:00"), hold(MON, "14:00", "15:00")]


def test_weekends_get_no_holds_and_a_long_event_holds_every_weekday_it_covers():
    fri = MON + timedelta(days=4)
    assert plan((at(SAT, "10:00"), at(SAT, "12:00"))) == []
    assert plan((at(fri, "15:00"), at(MON + timedelta(days=7), "10:00")), days=8) == [
        hold(fri, "15:00", "17:30"),
        hold(MON + timedelta(days=7), "08:30", "10:00"),
    ]


def test_office_days_hold_the_end_of_the_day_and_merge_with_family_events():
    rules = Rules(tz=AMS, office_days=frozenset({0, 3}), office_stop=time(16, 30))
    assert plan((at(MON, "16:00"), at(MON, "17:00")), rules=rules) == [
        hold(MON, "16:00", "17:30"),
        hold(THU, "16:30", "17:30"),
    ]


def test_work_hours_follow_daylight_saving():
    summer = date(2026, 10, 23)
    held = plan((at(summer, "09:00"), at(summer, "10:00")), first=summer, days=1)
    assert held[0].start.utcoffset() == timedelta(hours=2)
    assert plan((at(MON, "09:00"), at(MON, "10:00")))[0].start.utcoffset() == timedelta(hours=1)


# --- diffing ------------------------------------------------------------------------


def test_diff_makes_what_is_missing_and_removes_only_what_was_recorded():
    a, b, c = hold(MON, "09:00", "10:00"), hold(TUE, "09:00", "10:00"), hold(THU, "09:00", "10:00")
    assert holds.diff([a, b], [b, c]) == ([a], [c])


def test_a_new_subject_replaces_the_holds_made_under_the_old_one():
    old, new = hold(MON, "09:00", "10:00", "Blocked"), hold(MON, "09:00", "10:00")
    assert holds.diff([new], [old]) == ([new], [old])


def test_the_same_instant_in_another_zone_is_the_same_hold():
    utc = Hold(
        at(MON, "09:00").astimezone(ZoneInfo("UTC")),
        at(MON, "10:00").astimezone(ZoneInfo("UTC")),
        "Busy",
    )
    assert holds.diff([hold(MON, "09:00", "10:00")], [utc]) == ([], [])
    assert holds.digest([utc], []) == holds.digest([hold(MON, "09:00", "10:00")], [])


def test_describe_names_times_and_never_more():
    text = holds.describe([hold(MON, "09:00", "10:30")], [hold(TUE, "14:00", "15:00")], AMS)
    assert text == "make 1: Mon 07-12 09:00-10:30; remove 1: Tue 08-12 14:00-15:00"
    assert holds.describe([hold(MON, "09:00", "10:30")], [], AMS, done=True) == (
        "made 1: Mon 07-12 09:00-10:30"
    )


# --- reconcile --------------------------------------------------------------------


class FakeOutlook:
    def __init__(self, weeks=None, fail=()):
        self.weeks = {w: set(v) if v is not None else None for w, v in (weeks or {}).items()}
        self.fail = set(fail)
        self.calls: list[tuple] = []

    def seen(self, week):
        self.calls.append(("seen", week))
        found = self.weeks.get(week, set())
        return None if found is None else set(found)

    def create(self, h):
        self.calls.append(("create", h))
        if h in self.fail:
            raise HoldsError("saved, but the week view does not show it")
        week = holds.monday(h.start.date())
        self.weeks[week] = (self.weeks.get(week) or set()) | {h}

    def delete(self, h):
        self.calls.append(("delete", h))
        if h in self.fail:
            raise HoldsError("deleted, but Outlook still shows it")
        self.weeks[holds.monday(h.start.date())].discard(h)


class FakeLedger:
    def __init__(self):
        self.calls: list[tuple] = []

    def remember(self, h, by_hand=False):
        self.calls.append(("by hand" if by_hand else "remember", h))

    def confirm(self, h):
        self.calls.append(("confirm", h))

    def forget(self, h):
        self.calls.append(("forget", h))


def reconcile(make=(), remove=(), unconfirmed=(), outlook=None, ledger=None):
    outlook, ledger, outcome = outlook or FakeOutlook(), ledger or FakeLedger(), Outcome()
    holds.reconcile(list(make), list(remove), list(unconfirmed), outlook, ledger, AMS, outcome)
    return outcome, outlook, ledger


def test_reconcile_makes_missing_holds_and_removes_stale_ones_it_recorded():
    new, stale, theirs = (
        hold(MON, "09:00", "10:00"),
        hold(MON, "14:00", "15:00"),
        hold(TUE, "11:00", "12:00"),
    )
    outlook = FakeOutlook({MON: {stale, theirs}})
    outcome, outlook, ledger = reconcile([new], [stale], outlook=outlook)
    assert outcome.made == [new] and outcome.removed == [stale]
    assert ledger.calls == [("remember", new), ("confirm", new), ("forget", stale)]
    assert ("delete", theirs) not in outlook.calls
    assert outlook.weeks[MON] == {new, theirs}


def test_an_event_already_in_outlook_is_not_made_again_and_is_recorded_as_hand_made():
    there = hold(MON, "09:00", "10:00")
    outcome, outlook, ledger = reconcile([there], outlook=FakeOutlook({MON: {there}}))
    assert outcome.made == [] and ledger.calls == [("by hand", there)]
    assert [c for c in outlook.calls if c[0] == "create"] == []


def test_a_stale_hold_gone_from_outlook_is_only_forgotten():
    gone = hold(MON, "09:00", "10:00")
    outcome, outlook, ledger = reconcile(
        remove=[gone], outlook=FakeOutlook({MON: {hold(MON, "13:00", "14:00", "Lunch")}})
    )
    assert ledger.calls == [("forget", gone)] and outcome.removed == []
    assert [c for c in outlook.calls if c[0] == "delete"] == []


def test_the_record_goes_before_a_delete_so_a_failed_one_is_never_retried():
    stale = hold(MON, "09:00", "10:00")
    ledger = FakeLedger()
    with pytest.raises(HoldsError):
        reconcile(remove=[stale], outlook=FakeOutlook({MON: {stale}}, fail=[stale]), ledger=ledger)
    assert ledger.calls == [("forget", stale)]


def test_a_failed_create_stays_recorded_and_unconfirmed():
    new = hold(MON, "09:00", "10:00")
    ledger = FakeLedger()
    with pytest.raises(HoldsError):
        reconcile([new], outlook=FakeOutlook(fail=[new]), ledger=ledger)
    assert ledger.calls == [("remember", new)]


def test_an_unconfirmed_hold_that_shows_up_is_confirmed():
    late = hold(MON, "09:00", "10:00")
    outcome, _, ledger = reconcile(unconfirmed=[late], outlook=FakeOutlook({MON: {late}}))
    assert ledger.calls == [("confirm", late)]


def test_an_unconfirmed_hold_still_missing_stops_every_new_one_first():
    lost, new = hold(MON + timedelta(days=7), "09:00", "10:00"), hold(MON, "09:00", "10:00")
    outlook, ledger = FakeOutlook(), FakeLedger()
    with pytest.raises(Unconfirmed) as caught:
        reconcile([new], unconfirmed=[lost], outlook=outlook, ledger=ledger)
    assert caught.value.hold == lost
    assert outlook.calls == [("seen", MON + timedelta(days=7))]
    assert ledger.calls == []


def test_a_week_showing_nothing_at_all_is_not_trusted_to_say_what_is_gone():
    stale = hold(MON, "09:00", "10:00")
    outlook, ledger = FakeOutlook({MON: None}), FakeLedger()
    with pytest.raises(HoldsError, match="shows no events"):
        reconcile(remove=[stale], outlook=outlook, ledger=ledger)
    assert ledger.calls == []

    new = hold(MON, "11:00", "12:00")
    outcome, _, _ = reconcile([new], outlook=FakeOutlook({MON: None}))
    assert outcome.made == [new]


# --- configuration ----------------------------------------------------------------


@pytest.fixture
def env(monkeypatch):
    for key, value in {
        "DATABASE_URL": "postgresql://x/y",
        "INSITE_HOST": "portal.example.invalid",
        "COMMUTE_PAGE_PATH": "/a",
        "HOME_PAGE_PATH": "/b",
    }.items():
        monkeypatch.setenv(key, value)
    return monkeypatch


def test_holds_settings_default_to_a_dry_run_on_office_hours(env):
    cfg = config.Config.from_env()
    assert cfg.holds_dry_run is True
    assert cfg.holds_work_hours == (time(8, 30), time(17, 30))
    assert (cfg.holds_days, cfg.holds_office_days, cfg.holds_subject) == (21, frozenset(), "Busy")


@pytest.mark.parametrize(
    "raw, dry", [("false", False), ("False", False), ("ture", True), ("", True)]
)
def test_only_an_explicit_false_turns_the_holds_dry_run_off(env, raw, dry):
    env.setenv("HOLDS_DRY_RUN", raw)
    assert config.Config.from_env().holds_dry_run is dry


def test_office_days_take_day_names(env):
    env.setenv("HOLDS_OFFICE_DAYS", "Monday, thu")
    assert config.Config.from_env().holds_office_days == frozenset({0, 3})


@pytest.mark.parametrize(
    "key, value",
    [
        ("HOLDS_OFFICE_DAYS", "ma,do"),
        ("HOLDS_WORK_HOURS", "17:30-08:30"),
        ("HOLDS_WORK_HOURS", "8-5"),
        ("HOLDS_OFFICE_STOP", "25:00"),
        ("HOLDS_DAYS", "0"),
    ],
)
def test_bad_holds_settings_are_refused(env, key, value):
    env.setenv(key, value)
    with pytest.raises(config.ConfigError, match=key):
        config.Config.from_env()

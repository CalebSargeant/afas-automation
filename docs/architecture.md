# Architecture

## Components

| Component | Path | Role |
|---|---|---|
| Domain types | `src/afas_declaraties/models.py` | `ClaimType`, `DayState`, `Verdict`, `Reason`, `CalendarEvent`, `DayClassification`. No I/O. |
| Classifier | `src/afas_declaraties/classify.py` | `classify_day()` and `ClassifierConfig`. No I/O. |
| Calendar reader | `src/afas_declaraties/calendar_owa.py` | Parses Outlook Web `aria-label` strings; `read_week()` drives the page. |
| Calendar reader (MCP) | `src/afas_declaraties/calendar_mcp.py` | The browser-free alternative. `parse_event()` is pure; `read_range()` answers the same `(events, degraded)` contract. |
| MCP transport | `src/afas_declaraties/m365_mcp.py` | Device-code auth against Anthropic's multi-tenant app pair, refresh-token cache, JSON-RPC, paging. Stdlib only. |
| Entra sign-in | `src/afas_declaraties/entra.py` | Interactive Microsoft SSO as a state machine. |
| Session | `src/afas_declaraties/session.py` | `open_session()`: a Chromium context that is signed in and settled. |
| Credentials | `src/afas_declaraties/onepassword.py` | `get_field()` / `get_totp()` via the `op` CLI. |
| Portal driver | `src/afas_declaraties/insite.py` | The verzameldeclaratie form: rows, verification, draft creation. The business-kilometre form: `fill_trip()`. |
| Read-back | `src/afas_declaraties/readback.py` | What AFAS holds, read from *Mijn declaraties*. Build and submit trust this over the ledger. `trip_position()` matches trips by date and *Aantal*. |
| Alerts | `src/afas_declaraties/alerts.py` | Posts failed and skipped runs straight to Slack, without the database. |
| Ledger | `src/afas_declaraties/store.py` | Raw-SQL Postgres store, advisory lock, approval digest, interaction dedupe. |
| Config | `src/afas_declaraties/config.py` | `Config.from_env()`. No tenant-specific defaults. |
| Slack blocks | `src/afas_declaraties/slack_blocks.py` | `weekly_digest()`, `approval_card()`, `decided_card()`. Pure. |
| Slack daemon | `src/afas_declaraties/slackd.py` | Socket Mode app and the `/tmp/healthy` heartbeat. |
| Jaaropgaaf | `src/afas_declaraties/documents.py` | Picks the year's jaaropgaaf link, fetches it over the signed-in context and posts it to the tax pack. `pick()` is pure. |
| CLI | `src/afas_declaraties/cli.py` | `classify`, `digest`, `build`, `submit`, `jaaropgaaf`, `slackd`, `override`, `trip`, `ahead`, `leave`. |
| Recon tooling | `scripts/` | `bootstrap_session.py`, `explore_insite.py`. Dev only. |
| Chart | `charts/afas-declaraties/` | In-repo Helm chart, released with the image. |

## Control flow

### Classify

Runs nightly over a **trailing window** (default 9 days) rather than only
yesterday, so a day whose booking was cancelled after it was first seen gets
reconsidered. That reconciliation is what turns "I deleted the calendar entry"
into a question instead of a silently wrong claim.

`CALENDAR_SOURCE` picks which reader runs. Both answer `(events, degraded)` and
the classifier cannot tell them apart. There is **no fallback between them**:
quietly swapping the source a claim is derived from is how "the read failed"
turns into "there were no office days".

With `CALENDAR_SOURCE=mcp` (no browser):

1. `m365_mcp.token()` refreshes the cached Entra token, or fails immediately
   telling you to run the one-off login. It will not stop and wait for a device
   code, because a CronJob has nobody to type one.
2. `read_range()` pages `outlook_calendar_search` over the window, reaching a
   month further back than it needs so an absence that *started* earlier is
   still seen, then clips back to the window. All-day events expand across every
   day they span; a failed, partial or entirely empty read comes back degraded.

With `CALENDAR_SOURCE=owa` (the default):

1. `open_session()` launches a persistent Chromium context and navigates to the
   portal. If Entra answers, `sign_in()` runs; otherwise the existing session is
   accepted with no credentials entered at all.
2. `wait_until_settled()` blocks until the browser is on the application host
   **and** off any transient callback path.
3. `read_week()` navigates OWA's work-week view, harvests every element with a
   descriptive `aria-label`, and parses each one into a `CalendarEvent`. It
   returns `(events, degraded)`. If Outlook sends the browser to Entra instead,
   which it does from the page once the load has finished, `sign_in()` answers
   that too. Each week's log line names the page it read (host, path, title and
   language), never an event.

Either way:

4. `classify_day()` produces a `DayClassification` per date.
5. `store.record_day()` freezes each one.

The browser advisory lock is taken only when a browser is actually involved. It
exists to stop two corporate SSO sign-ins running at once; the MCP reader
performs none, so the nightly classification no longer queues behind a `build`
stuck in a sign-in flow.

### Build

Runs every morning at 06:00, and most mornings exits before opening a browser. A
month falls due on the 11th of the month after it, once `classify`'s trailing
window has passed its last day. `store.open_periods()` also returns any older
month that still holds an open day, so a month that failed once is picked up the
next morning instead of being lost.

1. `_plan_build()` works from the ledger alone: which due periods hold
   `store.claimable_days()` that no card or sent claim already covers. A period
   with only unresolved days raises one alert. Unresolved days are **not**
   claimed.
2. `readback.read_lines()` reads *Mijn declaraties*, and `readback.position()`
   sorts each day into filed, draft, absent or conflict. AFAS outranks the ledger:
   a filed day is marked `submitted` and not offered again, and a day holding
   another claim type or an unknown status goes to `needs_input` with an alert.
   `readback.complete()` refuses a read that lacks a day the ledger already has
   as `submitted`: a filed line stays on the list, so that read stopped short, and
   the declaration waits for the next run. The read after a click only has to
   show its own lines, so it is not checked this way.
3. For each absent day: `add_row()` (discovering the window index), `fill_row()`,
   `verify_row()`, `confirm_row()`.
4. `create_draft()` clicks the page-level `Aanmaken`, producing a
   *Declaratie voorbereiden* task the employee can still amend or delete. It is a
   no-op under `DRY_RUN`, which is the difference between submission state
   `drafted` and `awaiting_approval`. A live run reads the list again and requires
   the days to show as a draft.
5. Post the approval card to Slack, then record the submission with its
   `lines_digest` and mark the days `drafted`. The card goes first so a failed
   post leaves nothing recorded and the next morning tries again.

A live run also holds back when another draft of that claim type is open, because
the task list cannot tell two drafts apart. When that draft is the app's own (its
lines match a submission awaiting approval or approved), the month waits behind it
with one plain message and the job exits 0: the next `submit` sends it, and the
build after that drafts this month. Any other open draft (made by hand, edited,
rejected or failed) gets one alert, and the job exits 1 each day until it clears,
which keeps the cluster's alert on it.

A dry card offers corrections only. There is nothing behind it to approve, and
`approve_submission` refuses a `drafted` row, so a click on a rehearsal cannot
count after the flip to live.

A month that has gone in can still gain days, for example a day corrected after
the claim was sent. Those days go in a top-up: the next `round_no` for that period
and claim type, which is a declaration of its own in AFAS with its own card
(headed *top-up*) and its own approval. A new round opens only once the latest
one is `submitted`, so a period has at most one round in motion, and a round that
has gone in is never rewritten.

!!! danger "The final submission is live"
    *Declaratie insturen* on the draft task is the one irreversible step in
    the system, and `cli submit` performs it whenever `DRY_RUN=false`. Four
    gates stand in front of it: `DRY_RUN` defaults to true, an allow-listed
    Slack user must approve, the approval's `lines_digest` is re-derived from the
    ledger and must still match, and AFAS must show exactly the approved days as
    the only open draft of that type.

    Task selection matches the form slug, and two open drafts of the same claim
    type are refused rather than guessed -- the task list shows no period, and
    filing the wrong month cannot be undone.

### Submit

Runs daily at 07:00 and files whatever a human approved. Most mornings it reads
one row, finds nothing in `approved` and exits before opening a browser.

It takes **no period**. `build` works on months well behind today, so a submit
that woke on the 1st and worked out "last month" for itself would name a month
other than the one approved -- and the portal has no undo. The approved row
already carries `period_year` and `period_no`, and those are the only period this
uses. `--year`/`--period` exist for a manual run and must be given together.

Before each claim type:

1. Re-derive `lines_digest` from the ledger. If it no longer matches what was
   approved, the approval was for different content: the submission drops back
   to `awaiting_approval`, an alert goes out and nothing is filed.
2. Read *Mijn declaraties*. If every day is already filed, record that and do not
   click. The draft must hold exactly the approved days, or the approval is void:
   the submission goes to `failed`, an alert goes out and the next build starts
   over with a new card. If another draft of that type is open, the approval stands
   and tomorrow's run looks again. Neither case clicks anything.
3. `in_flight` is written **before** the click, so a process that dies mid-click
   cannot be read as "never submitted" and retried.
4. Read the list again. The submission becomes `submitted` only when AFAS shows
   every day with the manager. Anything else is `needs_reconciliation` with an
   alert.

A submission left in `in_flight` or `needs_reconciliation` is settled on the next
run by reading AFAS, never by clicking again. A state it cannot place, a rejection
say, goes to `failed` with an alert, and the next build asks a human about the days.
A live approval caught by a flip back to `DRY_RUN` is not filed: no browser opens,
the state returns to `drafted`, a Slack note says so, and going live again posts a
new card.

Without this job the approval click updates Postgres and stops there: the last
step into AFAS stays manual, which is the thing the pipeline exists to remove.

### Trips

A business trip by car is claimed by the kilometre on a form of its own. The
code is built on what that form was seen to do when it was used by hand:

- It takes **one trip per declaration**, entered on the page itself
  (`Window_0`), not in row dialogs.
- Its only button, *Aanmaken*, sends the claim **straight to the manager**. There
  is no draft. So here *Aanmaken* is the irreversible click, and it waits for an
  approval the way *Declaratie insturen* does for the other two.
- Its fields are AFAS's own ids, like the other forms': `Date`, the transport
  type `ViTr` (a lookup), the addresses `KmFr` and `KmTo`, the distance AFAS works
  out for the route `KmCa`, the count `Qu` and the explanation `Re`. Working the
  route out fills `Qu` by itself, rounded up, so `Qu` is set after it. The
  predefined places, the return switch, favourites and attachments are left
  alone. The page path is the only setting, `TRIP_PAGE_PATH`.
- *Aanmaken* is taken to be the page-level `Window_0_Actions_AntaUpdateCloseWebForm`.
  Before anything is clicked it must exist once and read *Aanmaken*; otherwise
  the run stops with `PortalChanged`.
- The claim list shows a trip as *Zakelijke kilometers*, with its date under
  *Datum* (or *Boekingsdatum* when *Datum* is empty) and its kilometres under
  *Aantal*. Nothing on the line says which trip it was.

The flow:

1. `trip add` records a trip: date, km, transport, from, to and a short purpose.
   A trip is the kilometres on top of whatever the day claims, never a second
   commute, so it lives in a table of its own and several can share a date.
2. Once the month is due, `build` reads the claim list. The trips on one date
   stand together: when AFAS holds exactly their kilometres with the manager they
   are recorded as filed, when it holds no trip that day they are claimed, and
   anything else goes to `needs_input` with an alert.
3. Each trip left is entered on the real form and every field is read back, and
   *Aanmaken* is found and checked but not clicked. One card lists every trip with
   the distance AFAS worked out for its route. The submission is `drafted` under
   `DRY_RUN`, `awaiting_approval` otherwise; the card's digest covers every value
   a trip is filed with.
4. `submit` re-derives that digest, before signing in and again from the exact
   list it is about to send. It reads the claim list and sends only when every
   trip is absent from it. `in_flight` is written before the first click. Each
   trip is entered and checked again, then sent.
5. The claim list is read once more, and the round is `submitted` only when AFAS
   shows every trip with the manager. A partial result is settled from AFAS on the
   next run: what went in is recorded, the round becomes `failed`, and the next
   build puts the rest on a new card. Nothing is ever sent twice to find out.

Trips are off unless `TRIPS_ENABLED=true`, and `DRY_RUN` still applies. With
trips on and no `TRIP_PAGE_PATH`, `build` refuses to run at all, and `submit`
holds trip declarations with one alert.

### Claim ahead

A month can be due before it ends. Asking for it (the digest's *Claim the rest of
\<month\> now*, or `cli ahead`) writes one row to `ahead_request`; `slackd` does no
more than that. The `ahead` job looks every ten minutes, takes the request before
anything signs in, and then:

1. Reads the calendar from today to the end of the month, like `classify` does.
2. Plans each working day not yet in the ledger from `BOOKING_WEEKDAYS`: office on
   those weekdays, home on the rest. A weekend, an excluded date, leave in the
   calendar or a calendar it could not read leaves the day for `classify`.
   `plan_ahead()` is the rule and has no I/O.
3. Records each planned day with the reason `planned_ahead`, then runs `build`
   for that month. Its card is headed *(claimed ahead)* and lists those days.

A request that failed stays `failed` and is not taken again until someone asks
again, because a run that signs in is never retried on its own.

`classify` treats a `planned_ahead` day it has not been told about by a human as
fixed: it compares the calendar with the plan instead of recording over it. A
mismatch (`ahead_mismatch()`: no booking on an office day, a booking on a home
day, leave on either) is said once in Slack. A day not yet submitted also goes to
`needs_input` with the reason `ahead_mismatch`, which voids any approval for it.
A submitted day is left exactly as it is, and the message says to correct it with
the manager.

### Leave from the calendar

The calendar says when leave is taken; AFAS only records it. The `leave` job
reads the calendar from two weeks back to `LEAVE_HORIZON_WEEKS` ahead, then signs
in to AFAS and reads the leave overview. A calendar it could not read for any day
ends the run before AFAS is touched: a day not read could hold leave or no longer
hold it.

`leave.plan()` has no I/O. It takes the calendar's leave days, the days AFAS
holds and the `leave_request` rows, and answers:

- new stretches of consecutive working days not yet asked for, one request each;
- rows still waiting whose days the calendar no longer shows as they were, which
  become `stale`;
- the same weekday off for `SERIES_MIN` weeks or more, as one weekly series, and
  a series whose end moved.

A request is `awaiting_approval` with a card that shows the hours and balance
AFAS counted when the form was filled but not sent. A stretch AFAS counts no
hours for, such as a public holiday, gets no card and no alert, and an approved
one AFAS now counts no hours for goes `stale`. **Approve and file** moves it
to `approved` in `slackd`, which never drives a browser. The next run files it:

1. Fills the form again. If AFAS now counts different hours, the row goes
   `stale` and the next run puts a new card.
2. Writes `in_flight`, clicks, and writes `requested` once the form closes. A
   click that raised, or a form that stayed open, is `needs_reconciliation` and
   an alert, and it is never clicked again.
3. Reads AFAS on every run. A request AFAS lists is `booked`, and one still
   waiting that AFAS already holds is closed on its card without filing.

A weekly series has no buttons: AFAS files a weekly day as one series through a
separate flow, so its card says where. A weekday in `PARENTAL_LEAVE_WEEKDAYS` is
parental leave and its card links to `PARENTAL_LEAVE_PATH`.

### Alerts

`alerts.alert()` posts straight to the Slack channel and never raises. It does not
touch the database, because a database that is down is one of the things it has to
report. The scheduled commands all go through the same wrapper in `cli.main()`:

- a crash, with the exception type and message;
- `SIGTERM`, which is how a deadline or a node drain arrives, with no exception to
  catch. `leave` only logs it: its next run checks any click left unfinished
  against AFAS and alerts only when AFAS does not list it;
- a run skipped because another job held the browser lock;
- a calendar it could not read, a week with no rows, and a due month with nothing
  in the ledger;
- a claim AFAS will not confirm, a draft that does not match the approval, and
  days that arrive after a claim was sent.

A condition that stays true until a human acts is said once, through the same
replay table Slack interactions use, and it only counts as said once the post went
through. Missing configuration still exits 2 without an alert, because the job has
no channel to post to yet.

## The classification rules

Evaluated in this order. The order is part of the design, not an accident.

| # | Condition | Verdict | Reason |
|---|---|---|---|
| 1 | Not a configured working weekday | `absent` | `weekend` |
| 2 | Date in `excluded_dates` | `absent` | `public_holiday` |
| 3 | **Calendar read degraded** | `ambiguous` | `calendar_degraded` |
| 4 | On leave in AFAS | `absent` | `leave_in_afas` |
| 5 | An out-of-office event, or an all-day event titled with a leave prefix, in the calendar | `absent` | `leave_in_calendar` |
| 6 | A desk booking present | `office` | `booking_present` |
| 7 | No booking, but a previous run froze this as office | `ambiguous` | `booking_withdrawn` |
| 8 | No booking | `home` | `no_booking` |

Rule 3 sits above everything that could produce a claim, so a broken calendar
read can never fall through to rule 8.

Rule 6 needs **three independent signals** to agree, checked in
`CalendarEvent.is_desk_booking()`: the event is all-day, the organiser matches a
configured booking organiser, and the subject starts with a configured prefix.
Matching on the subject alone is too weak, a meeting titled "Booking review" would
read as a desk booking, so a false positive needs three coincidences.

Rules 4 and 5 sit above rule 6 deliberately: a booking nobody cancelled must not
produce a commute claim for a day spent on leave.

!!! danger "Rule 3 is the one that matters"
    "No events found" and "the page did not load" look identical downstream.
    Treating the second as the first turns an outage into a month of
    working-from-home claims that were never true. Both readers therefore
    return a `degraded` flag alongside the events, and neither is allowed to
    turn a failure into an empty list. Never discard it. The rule only reaches
    days with no verdict yet: `classify` leaves a day that a good read already
    decided as it is.

    A read that fails outright, a refused sign-in included, is the same case.
    `classify` stops reading at the first failure, because reading on would mean
    signing in again, keeps the weeks it had already read, treats the rest as
    unread and says so in one alert. It does not crash.

    `read_week()` sets it when labels were harvested but every one failed to
    parse. `read_range()` sets it when the connector errored, when it said its
    answer was partial, when every event failed to parse -- and, unless
    `REQUIRE_CALENDAR_EVENTS=false`, when the whole window came back with no
    events at all. That last one is deliberate paranoia: a wildcard search that
    quietly stopped matching returns a clean, empty, entirely plausible answer.
    Being asked about a genuinely quiet week costs one Slack click.

!!! note "Rule 7 asks rather than assumes"
    Deleting a calendar entry after the fact is how the user says "I did not
    actually go in". That signal must not be lost, but it must not be acted on
    silently either: the two sources now disagree and only a human knows which
    was true.

Every classification carries `Reason` codes and an `evidence` dict. A verdict
without them is undebuggable three weeks later, which is exactly when someone
asks why a day was or was not claimed.

## The ledger

Raw SQL with idempotent DDL, no ORM and no migration tool, matching the house
pattern in `github-timesheet`.

### `claim_day`

Keyed by `day`. That is the central invariant, expressed structurally: a single
date physically cannot hold both a commute and a working-from-home claim, which
is what art. 31a lid 12 Wet LB 1964 requires. An invariant this important is
enforced by the database rather than by remembering to check.

A `CHECK` constraint also ties state to claim type: a day that will be claimed
must say what it is claiming, and a day that will not be claimed must not carry a
claim type that could later be read as one.

### State machine

```
planned ──> confirmed ──> drafted ──> submitted
   │            ^
   │            │ human override
   ├──> needs_input
   ├──> excluded
   └──> failed
```

Two write rules protect history:

- `record_day()` will not overwrite a day that is `submitted` or `drafted`, or
  one carrying a human override. The claim is filed and the ledger must keep
  saying what was filed, whatever the calendar says afterwards.
- `apply_override()` will not touch a `submitted` day, and returns `False` so the
  caller can say so out loud.

### `submission` and approval binding

`lines_digest()` produces a stable fingerprint of exactly which days would be
filed. A Slack approval is bound to that digest, so if the set of days changes
after the card is posted the digest moves and the approval is void. An approval
can never be replayed against different content.

### `trip`

One row per business trip, not keyed by date: several trips can share a date,
and a trip never stands in for the day's own claim. `state` runs `confirmed` (as
recorded) to `submitted`, with `needs_input` when AFAS disagrees and `excluded`
for `trip remove`. Only a `confirmed` trip whose date has passed is claimed.
`submission_id` names the round, and so the card and approval, it went out on.
A filed trip's date counts towards `complete()` like a filed day.

### `slack_interaction`

Socket Mode redelivers on reconnect. Every handler opens by inserting a dedupe
key; zero rows affected means Slack replayed the event. Without this, a
reconnect during an approval could submit the same declaration twice.

### `browser_lock()`

A namespaced `pg_try_advisory_lock`. It **yields `False` rather than blocking**,
so a job that cannot get the lock exits cleanly instead of queueing behind one
that may be stuck in an SSO flow. Two concurrent headless logins against one
corporate account is how an account gets locked.

## Slack

`slackd` holds a Socket Mode WebSocket, or, with `SLACK_HTTP=true`, serves
the same handlers over in-cluster HTTP for a Slack app whose socket another
service holds. Three properties are structural, not
preferences:

- **Exactly one replica.** Slack load-balances events across an app's sockets and
  delivers each event to exactly one of them, so a second replica gets a random
  subset and silently drops the rest. `strategy: Recreate`, replicas hard-coded
  in the template.
- **Ack first, then work.** Handlers acknowledge inside Slack's three-second
  budget, then write a single row. `slackd` **never drives Playwright**: it keeps
  the WebSocket process small, restartable, and unable to submit a claim on its
  own.
- **Every handler is idempotent.** Socket Mode redelivers on reconnect, so each
  handler opens with an insert into `slack_interaction`; zero rows affected means
  this is a replay.

Approvers come from `SLACK_APPROVER_IDS`, parsed into a frozenset and **never
lowercased**, because Slack ids are case-sensitive. An empty allowlist means any
channel member could approve a real submission, so `Config.from_env()` refuses to
start when `DRY_RUN=false` and the list is empty.

Health is a heartbeat file at `/tmp/healthy`, touched on connect and on every
handled event, checked by an exec probe. In Socket Mode there is no HTTP
server, no port, no Service and no Ingress. In HTTP mode there is a ClusterIP Service
and every request's Slack signature is checked.

## Portal and identity-provider quirks

These shaped the code more than anything else. The full list, with symptoms and
fixes, is in `.claude/COMMON_MISTAKES.md`; the load-bearing ones are summarised
here.

!!! warning "Entra keeps every sign-in pane in the DOM at once"
    On the password pane the email input is still visible with a non-zero box,
    merely parked in a corner, `aria-hidden` and untabbable. Playwright reports
    both fields as visible on both panes, so `is_visible()` cannot say which step
    is on screen. `entra._is_active()` discriminates with `offsetParent`, an
    `aria-hidden` ancestor check, `tabIndex` and the client rect. Getting this
    wrong re-clicks the shared `#idSIButton9` and submits an empty password.

!!! warning "Two InSite buttons read “Aanmaken”"
    `Window_<n>_Actions_AntaUpdateCloseWebForm` confirms **one row**;
    `Window_0_Actions_AntaUpdateCloseWebForm` files **the whole declaration**.
    They are addressed by id, never by label. `<n>` is a per-page-load counter
    and is discovered, never assumed.

!!! warning "`Periode` prefills to the current month"
    Not the booking date's month, and editing the date does not update it. Filing
    August days in September silently books them into period 9, with no error
    anywhere. Every row sets the period explicitly, after the date, and
    `verify_row()` asserts it before the row is committed.

!!! note "Shadow DOM, twice over"
    Each field id exists on both the custom-element host and the inner shadow
    `<input>`. Date and number values live on the inner input's property;
    `afas-reference` values live on the host's attribute. Reading the wrong one
    returns `None` and looks like an empty form.

!!! note "`Aantal` is disabled on the woon-werk form"
    One row is one day's travel both ways, fixed at `1,00` by the declaration
    profile. `set_or_verify_quantity()` checks `is_disabled()` first and asserts
    the value rather than writing it. Another profile might leave it editable, so
    the code adapts rather than assuming either way.

## Why scrape the calendar

This tenant grants no app registrations, so Microsoft Graph is unavailable. The
alternatives were a published-ICS capability URL, which is world-readable and
silently truncates to a rolling three-month window, or borrowing the access token
OWA mints in-page for its own first-party client, which is the token-replay shape
security tooling is built to flag. Driving the page as the signed-in user is the
honest option, and it reuses the Entra session the job already holds.

The fragile half, parsing `aria-label` strings, is kept out of the browser module
so it can be unit-tested against captured strings with no login required.

## Session lifetime

When the tenant suppresses the "Stay signed in?" prompt, Entra issues a
**non-persistent** session cookie that is discarded when the browser process
exits. A profile on disk therefore does not carry a usable session between runs,
and every run signs in afresh. That is acceptable at this cadence, and it is why
there is no session-keeper workload and why the browser profile is not a PVC.

## Security posture

- The 1Password service-account token is never read by application code. `op`
  reads it from the process environment itself.
- TOTP codes are fetched at the moment they are typed, never up front. The window
  is 30 seconds and page loads eat most of it, which is why `Credentials.totp` is
  a callable.
- `browser-profile/`, `traces/` and `artifacts/` are credential-grade: a saved
  profile is a replayable, MFA-satisfied corporate session and a trace holds full
  DOM, headers and cookies. They are gitignored and excluded from the Docker
  build context.
- `scripts/explore_insite.py` is read-only and never clicks a submit control.
- Pods run non-root, `seccompProfile: RuntimeDefault`, all capabilities dropped,
  read-only root filesystem where feasible.

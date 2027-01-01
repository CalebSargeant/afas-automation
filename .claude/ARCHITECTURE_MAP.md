# Architecture map

Python package `src/afas_declaraties/`, entrypoint `python -m afas_declaraties.cli`.
Commands: `classify`, `digest`, `build`, `submit`, `jaaropgaaf`, `slackd`, `override`, `trip`, `receipt`, `ahead`, `explore`, `leave`.
`submit` is LIVE when `DRY_RUN=false` -- it clicks the irreversible
*Declaratie insturen* action against the live portal, and *Aanmaken* on the
business-trip form, which files with no draft.

## Modules

| Module | Role | I/O |
|---|---|---|
| `cli.py` | argparse dispatch, one command per workload. Builds `ClassifierConfig` from `Config`, takes the browser lock, drives the rest. | - |
| `config.py` | `Config.from_env()`, frozen dataclass. No tenant-specific defaults. Refuses to start with an empty `SLACK_APPROVER_IDS` when `DRY_RUN=false`. | env |
| `models.py` | Domain types: `ClaimType`, `DayState`, `Verdict`, `Reason`, `CalendarEvent`, `DayClassification`. `CalendarEvent.is_desk_booking()` needs three signals to agree (all-day + organiser + subject prefix). | none, by design |
| `classify.py` | `classify_day()` turns evidence into a verdict. `ClassifierConfig` holds everything person/tenant-specific. Rules are asymmetric: office needs positive evidence, home is the residual, contradictions become a question. `plan_ahead()` plans a day not worked yet from the booking weekdays; `ahead_mismatch()` compares it with the calendar once it has passed. | none |
| `leave.py` | `plan()` turns the calendar's leave days, what AFAS holds and the `leave_request` rows into new requests (one per stretch of working days), stale rows, and weekly series (`SERIES_MIN` weeks of the same weekday) and series that moved. | none |
| `calendar_owa.py` | Reads Outlook Web. `parse_event_label()` (pure, unit-tested against captured `aria-label` strings) + `read_week()` which returns `(events, degraded)`. `read_week()` answers a sign-in Outlook asks for on the way (`answer_sign_in`) and names the page it read (host, path, title, `lang`) and, by `label_shape()`, every label it could not use, never label text. | Playwright |
| `calendar_mcp.py` | Reads the same calendar over the M365 MCP connector. `parse_event()` (pure, unit-tested against captured payloads) + `read_range()`, same `(events, degraded)` contract. All-day events expand across the days they span; a failed or empty read is degraded, never "no office days". | HTTPS |
| `m365_mcp.py` | The connector transport. Device-code sign-in against Anthropic's multi-tenant app pair, refresh-token cache, JSON-RPC, and `search()` which pages and reports whether the answer is complete. Stdlib only. | HTTPS, Entra |
| `entra.py` | Microsoft Entra sign-in as a **state machine**: account tiles / email / password / method picker / TOTP / stay-signed-in, in whatever order the tenant offers them. A pane it does not know fails after `STALL_SECONDS`. `_is_active()` is the whole trick (see COMMON_MISTAKES #1). | Playwright |
| `session.py` | `open_session()` context manager: persistent Chromium context, sign in if needed, `wait_until_settled()` on host **and** non-transient path, yield `(context, page)`. | Playwright, 1Password |
| `onepassword.py` | `get_field()` / `get_totp()` via the `op` CLI. `OP_DOCKER_IMAGE` runs it in a container for local dev. Token is read by `op` from the env, never by this module. | subprocess |
| `insite.py` | Drives the AFAS verzameldeclaratie form. `add_row` → `fill_row` (`set_text_field` / `set_reference` / `set_or_verify_quantity`) → `verify_row` → `confirm_row`, then `create_draft`. `fill_trip()` drives the business-kilometre form: one trip per declaration on `Window_0`, every field read back, and *Aanmaken* (which files) clicked only with `dry_run=False`. `fill_receipt()` does the same on the parking form and uploads the photo through the `MultiFile_search` component's own file chooser. `fill_leave()` fills the vacation form and reads the hours and balance without clicking; `send_leave()` is the click that files it. `PortalChanged` vs `InSiteError` is the retry/stop distinction. | Playwright |
| `readback.py` | What AFAS holds. `read_lines()` walks every page of *Mijn declaraties*, `parse_lines()` is pure and raises `PortalChanged` on anything it cannot read, `position()` sorts days into filed / draft / absent / conflict. Build and submit trust this over the ledger. `complete()` refuses a read missing a day the ledger has as submitted; reads that decide go through it, reads that confirm a click do not. `trip_position()` matches trips by date and *Aantal*; trip lines never count against a day's claim. `receipt_position()` matches parking receipts by date and line count. `read_leave()` reads the leave overview's spans; `parse_leave()` is pure. | Playwright |
| `alerts.py` | `alert()` / `notify()` post straight to Slack, never raise and never touch the database, because a dead database is something they have to report. | Slack |
| `store.py` | The claim ledger on the shared CNPG Postgres. Raw SQL, idempotent DDL, no ORM. `claim_day` is keyed by **date**, so a day physically cannot hold both a commute and a WFH claim. `browser_lock()` is a `pg_try_advisory_lock`. `lines_digest()` binds a Slack approval to exact content. `claim_slack_interaction()` dedupes Socket Mode redeliveries. `trip` holds business trips, several a day; `trips_digest()` binds an approval to every value a trip is filed with. `receipt` holds parking receipts with their photo; `receipts_digest()` includes the photo's sha256. `ahead_request` holds months asked to be claimed ahead; `question_day()` takes a mismatched day out of the claim and never touches a submitted one. `leave_request` holds leave put to Slack; `decide_leave()` moves only a range still `awaiting_approval`. | Postgres |
| `documents.py` | The jaaropgaaf: harvests InSite links (shadow roots too), `pick()`s the year's, fetches it over the signed-in context and posts it to the tax pack's intake. The real page's link is unseen until the first `--list`. | Playwright, HTTP |
| `explore.py` | `JS_DUMP` walks a page through open shadow roots; `summary()` keeps ids, labels and actions and drops every value, so `cli explore` can log it from the cluster. Shared with `scripts/explore_insite.py`. | none |
| `slack_blocks.py` | Block Kit builders: `weekly_digest()`, `approval_card()`, `trip_card()`, `trip_modal()`, `receipt_card()`, `receipt_modal()`, `leave_card()`, `series_card()`, `decided_card()`. Pure. | none |
| `slackd.py` | Socket Mode app, or signed in-cluster HTTP when `SLACK_HTTP=true`. Acks first, writes one row, touches the `/tmp/healthy` heartbeat. Never drives Playwright. | Slack, Postgres |

## Data flow

`CALENDAR_SOURCE` picks the reader. Both answer `(events, degraded)`, and there
is no fallback between them: swapping the source a claim is derived from
without saying so is how "the read failed" becomes "there were no office days".

```
OWA week  --read_week--.
                       |
M365 MCP  --read_range-+-->  CalendarEvent[]  --classify_day-->  DayClassification
                                                                     |
                                                              store.record_day
                                                                     v
                                                    claim_day (planned/needs_input/…)
                                                                     |
                          Slack digest + override  <---- unresolved_days
                                                                     |
                       claimable_days --> read AFAS --> insite rows --> Aanmaken
                                                                     |
                          Slack approval (lines_digest) --> read AFAS --> insturen
                                                                     |
                                       read AFAS --> submitted only if it shows them
```

`AFAS is an output format, not the system of record.` The ledger keeps knowing
what was worked where when a portal change, a rejected line or a lost session
loses the rest.

## State machine

`DayState`: `planned → confirmed → drafted → submitted`, with `needs_input`,
`excluded` and `failed` off to the side. `record_day` refuses to overwrite a day
that is `submitted`/`drafted` or carries an override; `apply_override` refuses a
`submitted` day.

`submission` is one row per period, claim type and `round_no`. Days that become
claimable after a round is `submitted` go in the next round, a top-up with its own
card and approval. Only the latest round moves; a filed round is never rewritten.

## Scripts (dev only)

- `scripts/bootstrap_session.py` seeds/refreshes `browser-profile/`. `--manual`
  opens a headed browser and types nothing for you.
- `scripts/explore_insite.py` dumps links, fields (through open shadow roots),
  custom elements, frames and XHR to `artifacts/`. Read-only, never submits.

Both write credential-grade output. `browser-profile/`, `traces/`, `artifacts/`
are gitignored and `.dockerignore`d.

## Deployment

Image `ghcr.io/calebsargeant/afas-declaraties`, `linux/arm64` (+ amd64). Helm
chart in-repo at `charts/afas-declaraties/`. CronJobs `classify` (23:30 nightly),
`digest` (Fri 16:00), `build` (daily 06:00, browser only when a month has work),
`submit` (daily 07:00), `leave` (working days 04:30, off by default), all Europe/Amsterdam,
`concurrencyPolicy: Forbid`, `backoffLimit: 0`. Deployment `slackd`, exactly 1
replica, `Recreate`, no Service, no Ingress (Socket Mode dials out), exec probe
on `/tmp/healthy`. Secrets via External Secrets Operator; non-secret config in a
ConfigMap. `/dev/shm` emptyDir for Chromium.

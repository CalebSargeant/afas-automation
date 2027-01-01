# AFAS Declaraties

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

Automated monthly travel and working-from-home expense claims for AFAS InSite.
It reads the work calendar out of Outlook Web, decides day by day whether that
was a commute or a day at home, keeps the decisions in a Postgres ledger, and
drives the InSite *verzameldeclaratie* form with Playwright to file the claim.
Anything ambiguous becomes a Slack question, and the irreversible submission
happens only after a human approves it.

This repository is public and contains **no employer identifiers**. Every example
value is a `<PLACEHOLDER>`; the real ones live in OCI Vault and cluster secrets.

## Features

- 📅 **Evidence-based classification**: an office day needs three independent
  signals to agree (all-day event, booking organiser, subject prefix), so a false
  positive needs three coincidences. Home is the residual.
- 🧾 **Postgres is the system of record**: AFAS is an output format. The ledger
  keeps every verdict with its reason codes and evidence, so "why was 12 August
  claimed?" has an answer three weeks later.
- 🚫 **Fails towards claiming less**: an outage, a contradiction or a withdrawn
  booking becomes `needs_input` and a question, never a guess. An omitted day
  costs a couple of euros; a wrong day is a false expense claim.
- 🔐 **Headless Microsoft SSO**: Entra sign-in driven as a state machine
  (account picker → email → password → TOTP → stay-signed-in, in whatever order
  the tenant offers), with credentials fetched from 1Password at the moment they
  are typed.
- 💬 **Slack in the loop**: a weekly digest, a day-correction modal, and a
  monthly approval card whose Approve button is bound to a digest of exactly
  which days would be filed. Socket Mode, so no inbound endpoint.
- 🛡️ **Dry run by default**: `DRY_RUN=true` ships as the default and gates the
  path that spends real money.
- 🐳 **Container and chart in one repo**: multi-arch image plus an in-repo Helm
  chart, released in lockstep.

## How It Works

### 1. Classify (nightly)

Reads the work week and turns each entry into a normalised event. There are two
readers and they answer the same `(events, degraded)` contract, so the
classifier cannot tell them apart:

| `CALENDAR_SOURCE` | How it reads |
|---|---|
| `owa` (default) | Drives Outlook Web with Chromium as the signed-in user and parses each `aria-label` |
| `mcp` | Calls the Microsoft 365 MCP connector over HTTPS. No browser, no SSO sign-in, no saved profile |

`mcp` is the better path where it is available. It removes the corporate SSO
login that must never be retried, the `browser-profile/` directory (a
replayable, MFA-satisfied session on disk), and Chromium itself from the
nightly job. It needs one interactive sign-in to mint a refresh token; see
[docs/setup.md](docs/setup.md#the-microsoft-365-mcp-connector).

There is deliberately no automatic fallback between the two. Silently swapping
the source a claim is derived from is how "the read failed" becomes "there were
no office days".

Every working day then gets a verdict:

| Evidence | Verdict | Claim |
|---|---|---|
| Weekend or a configured non-working day | `absent` | none |
| Out-of-office or an all-day leave event (`LEAVE_SUBJECT_PREFIXES`) in the calendar, or leave in AFAS | `absent` | none |
| Desk booking present (all-day + organiser + subject prefix) | `office` | commute |
| No booking | `home` | working from home |
| Calendar read degraded | `ambiguous` | ask a human |
| Booking withdrawn since a previous run froze the day as office | `ambiguous` | ask a human |

Each verdict is written to the `claim_day` table with its reason codes and
evidence. Days that are already `drafted`, `submitted` or human-overridden are
never rewritten.

### 2. Digest (weekly)

Posts the week to Slack: what was classified, what is still unresolved, and a
button to open a day-correction modal. Corrections land in the ledger as human
overrides, which subsequent nightly runs will not overwrite.

### 3. Build (daily, once a month is due)

Runs every morning and opens no browser unless a month has work to do, so a crash
costs a day rather than a month. A month falls due on the 11th of the month after
it, the first morning after classify has re-read its last day for the last time.
Build reads *Mijn declaraties* first, because AFAS outranks the ledger: a day
already filed, by hand or by an earlier run, is recorded as filed and not offered
again.

What is left goes on the InSite verzameldeclaratie form, one row per day. Each row sets the booking date, the
period and the quantity, then **reads the form back and verifies it** before the
row is committed. `Aanmaken` produces a draft task that the employee can still
amend or delete.

### 4. Approve

The draft is posted to Slack with a fingerprint (`lines_digest`) of exactly which
days it contains, and the Approve button carries that fingerprint. If the set of
days changed after the card was posted, the fingerprint moves and the approval is
refused rather than applied to different content. Approvals are also deduplicated
in Postgres, because Socket Mode redelivers on reconnect.

### 5. Submit

Runs every morning and files what a human approved. It reads AFAS before the
*Declaratie insturen* click and again after it, and a claim counts as filed only
when *Mijn declaraties* shows its lines with the manager.

### 5b. Claiming a month ahead (optional)

Some months are due before they end. With `BOOKING_WEEKDAYS` set (the weekdays a
desk is booked, e.g. `mon,thu`), the weekly digest offers **Claim the rest of
\<month\> now**, and `python -m afas_declaraties.cli ahead` does the same. The
`ahead` job, which looks every ten minutes, plans the month's remaining working
days from that pattern: office on the booking weekdays, home on the rest, and
nothing on a weekend, an excluded date, a day the calendar shows as leave or a day
already decided. Each is recorded with the reason `planned_ahead`, and the month
is built at once, ending at the usual card, which names the days claimed ahead.

Once each of those days has passed, `classify` compares it with the calendar
instead of rewriting it. No booking on a day claimed as office, a booking on a day
claimed as home, or leave on either is posted as a question. A day not yet filed
leaves the claim until it is corrected. A submitted day is never touched: AFAS has
no undo, so that one is fixed by hand with the manager.

### 5c. Booking leave from the calendar (optional)

The calendar is the source of truth for leave: an all-day event whose subject
starts with a `LEAVE_SUBJECT_PREFIXES` prefix is a day off. With
`LEAVE_PAGE_PATH` set, the `leave` job reads the calendar from two weeks back to
`LEAVE_HORIZON_WEEKS` ahead and AFAS's leave overview (`LEAVE_LIST_PATH`), and
compares them.

- Each new stretch of consecutive working days off becomes one vacation request.
  The job fills the AFAS form without sending it, reads the hours and the balance
  AFAS counts, and posts a card with **Approve and file** and **Reject**.
- The next run files an approved request, and only while AFAS still counts the
  hours the card showed. Otherwise the card says why and a new one follows.
- The same weekday off for three weeks or more is one weekly series, posted once
  as a card without buttons, because AFAS files a weekly day as one series. A
  weekday named in `PARENTAL_LEAVE_WEEKDAYS` is parental leave, and its card
  links to the parental leave portal (`PARENTAL_LEAVE_PATH`).
- Leave AFAS already holds is never asked for, and a request the calendar no
  longer shows is withdrawn, not filed.

A calendar it could not read asks for nothing and files nothing. `DRY_RUN` fills
the forms, logs what AFAS counts and writes nothing.

### 6. The jaaropgaaf (optional)

Daily from January to March, the `jaaropgaaf` job signs in, opens the InSite page
that lists the yearly salary statement (`DOCUMENTS_PAGE_PATH`), and fetches last
year's over the same browser session. It posts the PDF to a tax pack's intake
(`TAX_INTAKE_URL`, with `TAX_INTAKE_TOKEN`) and stops signing in once that year's
file is handed on. Which page and link hold it differs per employer: run
`jaaropgaaf --list` once, which posts the links that look like payroll documents
to Slack and fetches nothing, then set `DOCUMENTS_PAGE_PATH`. Until it is set, the
scheduled run does that listing itself, once a year, and then waits.

### 7. Business trips (optional)

A work trip by car, such as a company event at another venue, is claimed by the
kilometre on a form of its own. That form takes one trip per declaration and has
no draft: its only button, *Aanmaken*, sends the claim straight to the manager.
So on that form *Aanmaken* is the irreversible click, and it waits for a Slack
approval the way *Declaratie insturen* does for the other two.

Trips are recorded by hand, with the CLI or with **Add a trip** on the weekly
digest once trips are on. A future date is fine: it is claimed once it has
passed. On an office day, record only the kilometres on top of the commute,
because the commute goes through the woon-werk form.

```bash
python -m afas_declaraties.cli trip add 2026-09-03 42.5 --purpose "<PLACEHOLDER>" \
  --from "<PLACEHOLDER>" --to "<PLACEHOLDER>"
python -m afas_declaraties.cli trip list --period 2026-09
python -m afas_declaraties.cli trip remove <ID>
```

Trips follow the month. Once it is due, `build` reads *Mijn declaraties* and marks
any trip AFAS already holds as filed. It enters each remaining trip on the real
form, reads every field back, and posts one card with every trip, its kilometres
and the distance AFAS works out for the route. It never clicks *Aanmaken*. The
Approve button is bound to a digest of every value a trip is filed with.
`submit` checks that digest once more, sends each trip, and counts them as filed
only when *Mijn declaraties* shows each one with the manager, by date and
*Aantal*.

Trips are off unless `TRIPS_ENABLED=true`, and `DRY_RUN` still applies. With trips
on and no `TRIP_PAGE_PATH`, `build` refuses to run.

### When something goes wrong

A failed or skipped run posts to the Slack channel directly, without touching the
database, because the database being down is one of the things it has to report.
That covers a crash, a job killed at its deadline, a run skipped on the browser
lock, a calendar it could not read, a month with nothing in the ledger, and a
claim AFAS will not confirm. A claim the app cannot account for is
`needs_reconciliation`, and the next run reads AFAS to find out what happened. It
never clicks again to find out.

## Configuration

All configuration is environment variables. In production the secret ones arrive
from OCI Vault via External Secrets Operator, and the rest from a ConfigMap.

| Variable | Required | Default | Description |
|---|---|---|---|
| `DATABASE_URL` | Yes | - | Postgres DSN for the claim ledger, e.g. `postgresql://<PLACEHOLDER>`. Carries the password, so it is a credential |
| `INSITE_HOST` | Yes | - | AFAS InSite hostname, no scheme, e.g. `<PLACEHOLDER>` |
| `COMMUTE_PAGE_PATH` | Yes | - | Page slug for the commute (woon-werk) form, e.g. `<PLACEHOLDER>` |
| `HOME_PAGE_PATH` | Yes | - | Page slug for the working-from-home (thuiswerk) form, e.g. `<PLACEHOLDER>` |
| `CLAIMS_PAGE_PATH` | For build, submit | - | Page slug for *Mijn declaraties*, read to see what AFAS holds, e.g. `<PLACEHOLDER>` |
| `OP_SERVICE_ACCOUNT_TOKEN` | Yes | - | 1Password service-account token (`ops_<PLACEHOLDER>`). Read by the `op` CLI itself, never by this code |
| `OP_ITEM_NAME` | No | `Microsoft` | 1Password item holding the Microsoft credentials. Must expose `username`, `password` and a configured TOTP |
| `OP_VAULT` | No | `Private` | 1Password vault name |
| `SLACK_BOT_TOKEN` | For Slack | - | `xoxb-<PLACEHOLDER>`. Needs `chat:write` |
| `SLACK_APP_TOKEN` | For Slack | - | `xapp-<PLACEHOLDER>`, app-level token with scope `connections:write` (Socket Mode) |
| `SLACK_HTTP` | No | `false` | `true` when another service holds the Slack app's socket. `slackd` then serves signed clicks at `POST /slack/interactions` on port 8080. The chart sets it from `slackd.http.enabled` |
| `SLACK_SIGNING_SECRET` | With `SLACK_HTTP` | - | The Slack app's signing secret, used instead of `SLACK_APP_TOKEN` |
| `SLACK_CHANNEL_ID` | For Slack | - | Channel the digest and approval card are posted to, e.g. `<PLACEHOLDER>` |
| `SLACK_APPROVER_IDS` | If not dry run | - | Comma-separated Slack user ids allowed to approve. **Case-sensitive, never normalised.** Empty with `DRY_RUN=false` is a refusal to start |
| `DRY_RUN` | No | `true` | `false` actually creates declarations. This spends real money |
| `LOG_LEVEL` | No | `INFO` | Standard Python log level |
| `BROWSER_PROFILE_DIR` | No | `/tmp/browser-profile` | Chromium user-data dir. Must sit on a writable volume; the root filesystem is read-only |
| `CALENDAR_SOURCE` | No | `owa` | `owa` drives Outlook Web with Chromium; `mcp` reads the calendar over the Microsoft 365 MCP connector. Anything else is refused |
| `M365_TOKEN_JSON` | If `mcp` | - | The MCP token cache as JSON, straight from `m365_mcp login`. A refresh token, so it is a credential |
| `M365_TOKEN_CACHE` | No | `~/.m365-mcp-token.json` | Where that JSON is written. Must be writable: Entra rotates the refresh token on use |
| `M365_TOKEN_SEED` | No | - | A file holding the same JSON, if you would rather mount it than pass it as an env var |
| `M365_TENANT` | No | `organizations` | Entra authority segment. Only set it if sign-in resolves the wrong directory |
| `REQUIRE_CALENDAR_EVENTS` | No | `true` | Treat a working window with no calendar entries at all as a question, not as a week spent at home |
| `BOOKING_ORGANISERS` | No | the desk-booking tool | Comma-separated organiser names that mark a desk booking |
| `BOOKING_SUBJECT_PREFIXES` | No | `Booking` | Comma-separated subject prefixes, matched case-insensitively |
| `LEAVE_SUBJECT_PREFIXES` | No | `Leave/verlof` | Comma-separated subject prefixes of an all-day event that marks leave, busy or not, matched case-insensitively |
| `BOOKING_WEEKDAYS` | For claiming ahead | - | The weekdays a desk is booked, e.g. `mon,thu`. Claiming a month ahead plans these as office days and the other working days as home. A name it does not know is refused |
| `EXCLUDED_DATES` | No | - | Comma-separated ISO dates never claimed (leave, holidays the calendar does not carry) |
| `LEAVE_PAGE_PATH` | For booking leave | - | InSite path of the vacation request form, from the vault like the other page slugs, e.g. `<PLACEHOLDER>`. Empty keeps leave booking off |
| `LEAVE_LIST_PATH` | For booking leave | - | InSite path of the leave overview, read so nothing AFAS holds is asked for twice |
| `PARENTAL_LEAVE_PATH` | No | - | InSite path of the parental leave portal the weekly series card links to |
| `PARENTAL_LEAVE_WEEKDAYS` | No | - | The weekly day off that is parental leave, e.g. `wed`. A name it does not know is refused |
| `LEAVE_HORIZON_WEEKS` | No | `26` | How many weeks ahead the calendar is read for leave |
| `OP_DOCKER_IMAGE` | No | - | **Local dev only.** Runs the `op` CLI in a container so it does not block on a locked 1Password desktop app. Leave unset in the cluster |
| `DOCUMENTS_PAGE_PATH` | For jaaropgaaf | - | InSite path of the page that lists the jaaropgaaf, from the vault like the other page slugs, e.g. `<PLACEHOLDER>` |
| `TAX_INTAKE_URL` | For jaaropgaaf | - | The tax pack's intake endpoint, e.g. `<PLACEHOLDER>` |
| `TAX_INTAKE_TOKEN` | For jaaropgaaf | - | Bearer token the intake checks. A credential |
| `TAX_INTAKE_ITEM` | No | `jaaropgaaf-afas` | The tax pack checklist item the file fills |
| `TRIPS_ENABLED` | No | `false` | `true` claims the business trips recorded with `trip add`. `DRY_RUN` still applies |
| `TRIP_PAGE_PATH` | If trips are on | - | The whole path of the business-kilometre form, from the vault like the other page slugs, e.g. `<PLACEHOLDER>`. `build` refuses to run with trips on and this unset |
| `TRIP_TRANSPORT` | For `trip add` | - | AFAS transport code a trip is recorded with when `--transport` is not given: `11` petrol, `12` diesel, `13` (plug-in) hybrid, `14` electric, `15` other fuel, `21` motorbike |

Nothing has a tenant-specific default. Every identifying value arrives from the
environment, because this repository is public.

## Deployment

The image is `ghcr.io/calebsargeant/afas-declaraties`, built for `linux/arm64`
(the target node pool) and `linux/amd64`. The Helm chart lives in this repo at
`charts/afas-declaraties/` and is released in lockstep with the image.

```bash
helm lint charts/afas-declaraties
helm template afas-declaraties charts/afas-declaraties \
  -f charts/afas-declaraties/ci/default-values.yaml
```

Workloads, all in `Europe/Amsterdam`:

| Workload | Kind | Schedule |
|---|---|---|
| `classify` | CronJob | nightly 23:30 |
| `digest` | CronJob | Fridays 16:00 |
| `build` | CronJob | daily 06:00, acts when a month is due |
| `submit` | CronJob | daily 07:00 |
| `jaaropgaaf` | CronJob | daily 09:00 in January to March. Off by default |
| `ahead` | CronJob | every 10 minutes, 07:00 to 21:50; builds a month only when asked to claim it ahead. Off by default |
| `leave` | CronJob | working days 04:30; asks for new leave and files approved requests. Off by default |
| `slackd` | Deployment | always on |

Every browser job runs with `concurrencyPolicy: Forbid`, `backoffLimit: 0`, an
`activeDeadlineSeconds` and `startingDeadlineSeconds: 600`. **Browser jobs are
never retried**: a retried corporate SSO login risks account lockout.

`slackd` is exactly one replica with `strategy: Recreate`, no Service and no
Ingress. Slack Socket Mode dials out, and Slack load-balances events across an
app's sockets, so a second replica would silently drop half the clicks. When
another service holds the app's socket, `slackd.http.enabled` adds a ClusterIP
Service and that service passes the clicks on. Health is
an exec probe against a heartbeat file at `/tmp/healthy`.

Pods run non-root with `seccompProfile: RuntimeDefault`, all capabilities
dropped, a read-only root filesystem where feasible, a writable `/tmp` emptyDir
and a `/dev/shm` emptyDir (Chromium crashes on the default 64 MB).

Secrets are delivered by External Secrets Operator against the estate's
`ClusterSecretStore`; non-secret configuration is a ConfigMap.

## Troubleshooting

- **`op` hangs, then times out after 30s, locally**: the 1Password CLI is waiting
  on the locked desktop app. Set `OP_DOCKER_IMAGE=<PLACEHOLDER>` to run it in a
  container instead. In the cluster the same timeout means
  `OP_SERVICE_ACCOUNT_TOKEN` is missing or invalid.
- **Sign-in fails with an empty password**: Entra keeps every pane in the DOM at
  once, so visibility alone cannot say which step is on screen. See
  `.claude/COMMON_MISTAKES.md` entry 1.
- **A claim landed in the wrong payroll month**: `Periode` prefills to the
  *current* month, not the booking date's month. Every row sets it explicitly and
  verifies it. See `.claude/COMMON_MISTAKES.md` entry 4.
- **`PortalChanged` raised**: a control could not be found at all, meaning InSite
  moved. Stop and re-run `scripts/explore_insite.py` to dump the live form. Do
  not retry.
- **Everything classified as home for a whole week**: check for
  `Reason.CALENDAR_DEGRADED` in the ledger. A degraded calendar read is meant to
  produce `needs_input`, never a home day.
- **Slack buttons do nothing**: `slackd` must be exactly one replica, and the
  clicking user's id must be in `SLACK_APPROVER_IDS` (case-sensitive).

Run `python -m pytest` for the fast feedback loop; the classifier and calendar
parser tests need no browser, network or database.

## License

MIT License - see [LICENSE](LICENSE) file for details.

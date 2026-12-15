# A month can be claimed ahead, and is checked once its days have passed

Status: accepted

## Context

Some months are due before they end. Until now the only way was to override every remaining working day by hand and run a one-off build. That worked, because `claimable_days` takes confirmed overrides and `_plan_build` has no date guard, but nothing recorded that those days were claimed before they happened, and nothing checked them afterwards.

## Options considered

1. **Keep doing it by hand.** No code, and no record or check.
2. **Plan from the calendar's bookings.** Bookings for weeks ahead may not exist yet, so the plan would depend on when it was asked for.
3. **Plan from the weekly booking pattern, record the days as planned ahead, build at once, and compare each day with the calendar once it has passed.**

## Decision

Option 3.

- Slack (a digest button) and the CLI only write a request. `slackd` still never drives a browser.
- An `ahead` CronJob looks every ten minutes, takes a request before anything signs in, plans the month and runs `build` for it. A failed request is not taken again until someone asks again.
- The calendar is read only to leave out leave, and an unreadable day is left out rather than planned.
- `classify` never records over a day planned ahead. A mismatch is a question; a day not yet filed leaves the claim; a submitted day is never touched.

## Rationale

Claiming ahead is a bet on the future, which this system otherwise refuses to make. Recording it as such, and checking it afterwards, keeps the bet visible and turns a lost bet into a question rather than a silent false claim.

## Consequences

- A day claimed ahead that turns out wrong after it was filed can only be corrected by hand with the manager. The question says so.
- The `ahead` job starts a pod every ten minutes in the day, almost always for one query.
- Days overridden by hand before this existed carry no `planned_ahead` reason, so they are not checked afterwards.

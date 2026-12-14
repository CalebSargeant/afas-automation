# Business trips are approved before Aanmaken, and matched by date and kilometres

Status: accepted

## Context

Business trips by car are claimed on a form of their own. It takes one trip per declaration, and its only button, *Aanmaken*, sends the claim straight to the manager. There is no draft to check, unlike the verzameldeclaratie, where *Aanmaken* only makes a task the employee can still delete. The claim list shows a trip's date, status, kind (*Zakelijke kilometers*), *Aantal* and *Toelichting*, and nothing that says which trip it was. Several trips can fall on one day, and on an office day a trip is only the kilometres on top of the commute.

## Options considered

1. **Treat Aanmaken as the draft step, as on the other forms.** It files the claim, so `build` would file every trip without an approval.
2. **A card and an approval per trip.** One click per approval, and a card for every trip.
3. **One card per month listing every trip.** The approval is bound to a digest of every value a trip is filed with. `build` enters and checks each trip but never clicks; `submit` re-checks the digest and clicks *Aanmaken* once per trip.

## Decision

Option 3.

- Trips live in a table of their own, not keyed by date, and never count against a day's commute or home claim.
- AFAS is read before anything is sent. The trips on one date stand together: filed when AFAS holds exactly their kilometres with the manager, claimed when it holds no trip that day, a question for a human otherwise.
- The form's field ids are AFAS's own and live in the code. Its path is the one setting, `TRIP_PAGE_PATH`, from the vault.
- Trips are off unless `TRIPS_ENABLED=true`, and `DRY_RUN` still applies. With trips on and no path, `build` refuses to run.

## Rationale

A false expense claim is the failure this system may not have, and on this form a click cannot be taken back. Reading AFAS first, binding the approval to exact values and confirming each trip on the claim list afterwards keep the trip path to the same standard as *Declaratie insturen*.

## Consequences

- A run that dies between two trips leaves a month partly filed. The next `submit` settles it from AFAS, and the next `build` puts what is left on a new card. Nothing is sent twice to find out.
- The claim list cannot tell two trips on one date apart beyond their kilometres. Any doubt goes to a human.
- *Aanmaken* is assumed to be `Window_0_Actions_AntaUpdateCloseWebForm`, as on the other forms. Every rehearsal checks it exists once and reads *Aanmaken* before a card is posted.
- The predefined places, the return switch, favourites and attachments are not used. Addresses are typed.

# Demonstration script (about 10 minutes)

For the local container stack with the synthetic demonstration database. Automation has exercised each step against
the running application; **no person has rehearsed or presented it**. Rehearse it once before showing it. Do not show
secrets, tokens, local paths or the contents of `secrets/`.

## Setup, before the audience arrives

From the repository root, in PowerShell, with Docker Desktop running:

```powershell
python scripts/make_local_secrets.py          # first time only; never overwrites
python scripts/setup_local_demo.py --reset    # fresh synthetic data and the four demo accounts
```

The database keeps the passwords it was first created with, so start the stack from the same checkout each time (the
one that holds `secrets/`).

For the optional monitoring view, create its password once and start the overlay
(`docs/operations/observability-local.md`):

```powershell
python -c "import secrets,pathlib; p=pathlib.Path('secrets/grafana_admin_password'); p.exists() or p.write_text(secrets.token_hex(16))"
docker compose --env-file deploy/demo.env -f compose.yaml -f compose.observability.yaml up -d --wait
```

Accounts are `demo.admin`, `demo.clinician`, `demo.scheduler` and `demo.viewer`. Copy a password to the clipboard
without printing it:

```powershell
Get-Content secrets\demo_admin_password -Raw | Set-Clipboard
```

Open `http://127.0.0.1:8080` in two browser windows (the second one private, so the sessions are separate). Leave
window B signed in as `demo.scheduler`. Use window A for everything else, and sign it in as `demo.scheduler` just
before the 4:00 step. Reloading a page signs you out: the token is kept in memory only. A session lasts 30 minutes.

## Script

| Min | Say | Show |
|---|---|---|
| 0:00 | "A portfolio simulation with synthetic data. Not a medical product, not production-ready, no compliance claim." | the notice in the README |
| 1:00 | "What you can do depends on your role." | sign in as `demo.admin`: dashboard, full navigation. Sign in as `demo.viewer`: fewer pages; type `#/patients` in the address bar and show the refusal |
| 2:30 | "Lists are searched and paged on the server." | as `demo.clinician`: Patients, search by the start of a last name, page, press "Register patient" with an empty form to show the error summary, then register a synthetic patient |
| 4:00 | "Two people edit the same visit." | both scheduler windows: Appointments, set From and To to one future date, press Reschedule on the same row, choose different times. Confirm in window A, then in window B: B is told the appointment changed and nothing is overwritten |
| 5:00 | "A provider cannot be double-booked." | book an appointment over an existing scheduled one for the same provider |
| 6:00 | "Changes leave audit events; integration activity is tracked without message content." | as `demo.admin`: Audit Logs filtered by action `appointment.update`; HL7 Integration; FHIR Explorer, open one resource |
| 7:30 | "Liveness and readiness are different." | in a terminal: `curl.exe http://127.0.0.1:8080/api/health` and `/api/ready`; then `docker compose --env-file deploy/demo.env stop db`, repeat (`/health` 200, `/ready` 503), `docker compose --env-file deploy/demo.env start db`, show recovery without restarting the API |
| 8:30 | "Sign-in is rate limited." | eleven wrong passwords, then "Too many requests". Everyone on this computer shares one limit, so **do this last** or wait a minute |
| 9:15 | "What is not verified." | the limitations in `docs/portfolio/production-readiness.md`: no independent security review, no screen-reader testing, no TLS, one machine, reads and sign-ins are not audited |

## Recording

Record the browser window only, at 1440 x 900 or similar, so that no desktop, terminal history or file path appears.
Start the recording after signing in, or crop the password field. Screenshots taken during verification are kept
outside the repository; take new ones from your own rehearsal if you want them in a portfolio.

## If something fails live

Say so, show the matching limitation, and move on. Do not edit data or code on screen.

## After

`docker compose --env-file deploy/demo.env -f compose.yaml -f compose.observability.yaml stop` keeps the data.

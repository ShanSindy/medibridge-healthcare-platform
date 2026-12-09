# Demonstration script (about 10 minutes)

Follows the outline in `demo-and-accessibility-plan.md`. **Rehearse it once before showing it: this script has not
been performed in front of anyone, and the container-based parts have never been run.** Use the synthetic dataset only
(`docs/synthetic-data.md`). Do not show secrets, tokens, local paths, hostnames or database names; blur or crop the
address bar if a path appears.

## Setup (before the audience arrives)

1. Start the backend and frontend as in `docs/getting-started.md` (or the Compose stack once it has been run for
   real). Load the demonstration data with `seed_demo_data.py`.
2. Have two browser windows signed in as two different operators for the conflict step.
3. Have a terminal ready with `curl http://127.0.0.1:8000/health` and `/ready`.

## Script

| Min | Say | Show |
|---|---|---|
| 0:00 | "This is a simulation with synthetic data only. It is not a medical product, not production-ready, and I am not claiming compliance." | the README banner and `docs/portfolio/production-readiness.md` verdict |
| 1:00 | "Sign-in is role based; what you see depends on your permissions." | sign in; dashboard; sign in as a read-only role and show the missing actions |
| 2:30 | "Lists are searched and paged on the server." | patients: search, page; create one with a validation error, then fix it |
| 4:00 | "Two people edit the same visit." | window A and B open the same appointment; A reschedules; B saves and gets the conflict message; B re-reads and saves again. Then cancel from the stale window and show the same protection |
| 5:30 | "Times are stored as instants and shown in a named zone." | an appointment near a clock change |
| 6:30 | "Everything that changes data leaves an audit event; HL7 messages are tracked without their content." | audit log and HL7 activity views |
| 7:30 | "Liveness and readiness are different." | `curl /health` and `/ready`; optionally stop the database to show `/ready` 503 while `/health` stays 200, then start it and show recovery without restarting the API (this was observed on a private test database, see `load-and-fault-testing.md`) |
| 8:30 | "Login is rate limited per client." | ten wrong logins, then the 429 with `Retry-After` |
| 9:15 | "What I did not verify." | the "not verified" rows of the readiness table: containers, accessibility with real assistive technology, memory soak, independent review |

## If something fails live

Say so, show the corresponding row of the readiness table, and move on. Do not edit data or code on screen.

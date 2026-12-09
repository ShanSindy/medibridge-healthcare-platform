# Runbooks and incident templates (templates, not yet exercised)

These are starting points. A runbook is not trusted until someone has followed it during a drill.
Replace bracketed items when a deployment exists.

## Runbook template

```
Title:
Applies to: [service, environment]
Trigger: [alert name or symptom]
Impact: [who or what is affected]
Safety: [what not to do; data and credentials never pasted into tickets or chat]
Diagnosis:
  1. [command or dashboard] -> [expected output]
Mitigation:
  1. [step] -> [expected result]
Verification: [how to know it is fixed; include GET /ready]
Escalation: [who, when]
Last exercised: [date, or "never"]
```

Concrete runbooks for the local stack are in `runbooks.md`.

## Initial runbooks to write and drill

| Runbook | First checks |
|---|---|
| Not ready (503 from `/ready`) | `/health` still 200? database reachable from the task? connections or credentials changed? pool exhausted? recent deploy? |
| Failed release | deployment events, task logs, migration task result; roll back to the previous image tag; never edit the schema by hand |
| Database restore | choose the restore time, restore to a **new** instance, verify row counts and the migration state (`alembic current`), repoint, keep the old instance until verified |
| Credential or secret exposure | rotate the secret, restart tasks, review access logs, record the exposure window; rotating the signing key signs everyone out |
| Login flood | confirm 429 behaviour, check the edge rule, block the offending range at the edge; do not lower the application limits |
| Cost alert | find the resource by tag, scale or stop the environment, record the cause |

## Incident record template

```
Incident: [short title]            Severity: [1 to 3]      Status: [open / mitigated / closed]
Detected: [time, how]              Mitigated: [time]       Resolved: [time]
Impact: [users, data, duration; state plainly whether any data could have been exposed]
Timeline: [time - event, one per line]
Cause: [what, why it was possible]
What went well / badly:
Follow-up actions: [owner, due date, tracked where]
Data involved: [synthetic only / otherwise -> follow the applicable obligations; seek advice]
```

Severity: 1 = service unavailable or possible data exposure; 2 = degraded or a security control
bypassed; 3 = minor or cosmetic. If real patient data were ever involved, legal and regulatory
reporting duties would apply and are **not** covered by this template.

## Review habit

After every incident or drill, update the runbook and set "Last exercised". A runbook never exercised is
listed as such in the readiness assessment.

# Synthetic demonstration data

MediBridge has two ways to show the dashboard with data, and they are kept apart on purpose.

| | Standalone demo mode | API-connected synthetic environment |
|---|---|---|
| What it is | The frontend built with `VITE_DATA_SOURCE=demo` (the default) | The real backend and frontend (`VITE_DATA_SOURCE=api`) on a database loaded with synthetic records |
| Data | A small set of fixed records bundled into the demo build | The dataset described below, loaded into one authorized database |
| Network | None | The backend API, with sign-in |
| Size | Dozens of records | About 1,000 patients, 5,000 appointments, 10,000 HL7 messages and 15,000 audit events |

An API-mode frontend build contains no synthetic records: it only shows what the backend returns, so the large dataset never enters a frontend bundle. Everything below concerns the second column.

All of it is fictional. There is no real patient information anywhere in it, and nothing in it describes a real operation.

## What the dataset contains

`synthetic_dataset.py` generates it, `seed_synthetic_dataset.py` loads it. The default profile (`PHASE6`) produces:

| Table | Rows | Notes |
|---|---|---|
| `patients`, `patient_identifiers` | 1,000 | Invented names; ages from newborn to 90 in four bands; MRNs `SYN-000001` to `SYN-001000` in the same MRN system the HL7 service uses. Registered over twelve months (about a third in the first month, as an initial load); 300 of them through an HL7 ADT^A04 message |
| `providers` | 50 | 15 specialties in proportions that favour primary care; `example.org` addresses (a reserved domain) and 555-01XX phone numbers (a reserved range); some have no phone or e-mail, as the backend allows |
| `appointments` | 5,000 | About a year of history up to the anchor and four weeks ahead. Weekdays only, 13:00 to 21:00 UTC, with a visit length that depends on the specialty. Past visits are `completed` or `cancelled`; future visits are `scheduled` or `cancelled`. About 14% are cancelled; a gentle rise over the year and a lull around the new year give the dashboard a trend |
| `hl7_messages` | 10,000 | ADT^A04 and ADT^A08 from three invented sending applications and three facilities; unique control IDs; all with status `processed` |
| `audit_logs` | 15,000 | Only actions the backend audits (see below), attributed to users that already exist |

The counts are exact for the default profile and are checked by tests. They are targets for this dataset, not a claim about any real clinic.

### Coherent, not just plentiful

- An appointment's patient is registered before the appointment is made, a patient is never booked twice at the same time, and a provider's live appointments never overlap (the database also enforces this).
- Specialties see sensible patients: pediatrics sees minors; obstetrics and gynecology sees adult women; the adult specialties see adults.
- Patients tend to return to the provider they saw before.
- Every record has one creation event in the audit trail; later events (updates, cancellations) come after it and refer to a record that exists.
- Each audit event with source `hl7` has a tracked HL7 message of the same type within two seconds, and each HL7-registered patient has a `patient.create` event with source `hl7`. The remaining ADT^A08 messages matched what was already stored, so they left no audit event, which is how the backend behaves.

### What was deliberately not invented

The backend decides what is possible, so the dataset stays inside it:

- **HL7 status.** The table would accept `failed`, but the backend records a message only when it was processed. Every generated message is `processed`.
- **Audit actions.** Only `patient.create`, `patient.update`, `provider.create`, `appointment.create`, `appointment.update` and `appointment.cancel`, all with outcome `success`. Reads, sign-ins, failed attempts and deletions are not audited by the backend, so none appear. Every event carries `"synthetic_dataset": "medibridge-synthetic-v1"` in its details so it cannot be mistaken for a record of real operations. That also means the volume of `patient.update` events (about 7,900) comes from repeated demographic updates, mostly HL7 ADT^A08, not from a pattern anyone observed.
- **Availability, working hours, referrals, clinical content, FHIR resources beyond what the backend serves.** The backend has none of these, so none are created.
- **Users.** The tool creates no users or passwords. It attributes audit events to existing active users: administrators for provider and HL7 activity, administrators and clinicians for patient edits, administrators and schedulers for appointments. At least one active administrator must exist; without clinicians or schedulers, an administrator takes their events.

## Reproducibility

The generator uses its own small pseudo-random generator (SplitMix64) instead of Python's `random`, so the same inputs give identical rows on every platform and Python version. The inputs are the profile, `--seed` (default `20261209`), `--anchor` (default today at 00:00 UTC; the history ends there) and the ids of the users the audit events are attributed to. The command prints a SHA-256 digest of everything it wrote; equal digests mean equal data. A test pins the digest of a small profile, so any change to the generator is deliberate.

All timestamps are UTC instants. Because the anchor moves the whole history, two loads with different anchors are the same shape on different dates, not the same rows.

## Creating an isolated API-connected environment

Use a database created only for this. Never use your normal development database, the historical test databases, or any database that holds real data.

1. Create a new, empty database and set `DB_NAME` to it. Apply the migrations (`python migrate.py`) and create at least one administrator with `provision_user.py`. Clinician and scheduler users are optional but make the audit trail more varied.
2. As the database owner, authorize it with the same marker `seed_demo_data.py` uses ([getting-started.md](getting-started.md), step 7). The tool refuses every database that does not carry the exact marker for its name and OID, and it never sets the marker itself.
3. Check, then load:

   ```bash
   python seed_synthetic_dataset.py --database medibridge_synth --dry-run
   python seed_synthetic_dataset.py --database medibridge_synth --confirm-synthetic-demo
   ```

4. Run the backend against that database and build the frontend in API mode (`VITE_DATA_SOURCE=api`, `VITE_API_BASE_URL` pointing at the backend). Sign in as one of the users from step 1.

## In the local Compose stack

One command creates a database named `medibridge_synth` inside the stack's own PostgreSQL, applies the migrations,
creates `demo.admin`, `demo.clinician`, `demo.scheduler` and `demo.viewer`, authorizes the database and loads the dataset:

```powershell
python scripts/make_local_secrets.py        # once
python scripts/setup_local_demo.py          # safe to repeat
python scripts/setup_local_demo.py --reset  # delete the demonstration database and build it again
```

Each account's password is generated into `secrets/demo_<role>_password` (git-ignored); open the file to sign in.
While the demonstration database is in use, add `--env-file deploy/demo.env` to `docker compose` commands: without it
Compose points the API back at the `medibridge` database. The command never touches `medibridge`.

## Safety and failure behaviour

The target checks are those of `seed_demo_data.py`, reused rather than rewritten: `--database` must equal the configured `DB_NAME` and the connected database, must not be a protected name (`medibridge`, `medibridge_test`, `medibridge_ci_test`, `postgres`, the templates), the connected role and port must match, the session must be READ COMMITTED with the pinned `search_path`, and the marker must match. All six tables the dataset fills (`patients`, `patient_identifiers`, `providers`, `appointments`, `hl7_messages`, `audit_logs`) must be empty, checked again under lock inside the writing transaction.

Everything is written in one transaction and verified before `COMMIT` (row counts, and that every audit event refers to a record that exists). A failure at any point rolls everything back and reports a sanitised message; the command never prints credentials. It never updates or deletes rows, and it does not remove the database: removing a synthetic database is the owner's decision, made outside this tool. Exit codes are those of `seed_demo_data.py` (0 loaded, 2 invalid arguments or an inconsistent profile, 3 target refused, 4 tables not empty, 5 database unavailable, 6 outcome unknown) plus 7 for no active administrator.

On the development machine the default profile loads in under a second (measured 0.6 s, generation and insertion together, on local PostgreSQL); the command's own statement timeout is 60 seconds.

## Limits

- The data is plausible, not realistic. Name and age distributions, visit counts and cancellation rates were chosen to give useful filtering, paging and dashboard trends, not to model any population.
- It does not test daylight-saving behaviour by itself: appointments are on a fixed UTC grid, so a viewer's time zone decides how they fall across clock changes.
- Large-list behaviour of the frontend (rendering, paging, filtering) is checked in the integrated verification, not by this tool.
- The tool covers the backend as it is. If the backend later audits more actions or records more HL7 outcomes, the generator needs to follow.

# Healthcare interoperability

What MediBridge implements of HL7 v2 and HL7 FHIR R4, how it behaves, and where it
stops. All examples are synthetic. MediBridge has not been tested against live hospital
or EHR systems and has not been checked with HL7 or FHIR validation tools, so it does not
claim conformance to either standard.

## HL7 v2 and FHIR in brief

- **HL7 version 2** is the long-established messaging standard inside hospitals. Systems
  send pipe-delimited event messages; an *ADT* (admission, discharge, transfer) message
  tells other systems that a patient was registered or that their details changed.
  The receiver usually answers with an acknowledgment (ACK).
- **HL7 FHIR** is a newer, resource-oriented standard. Data such as a Patient or a
  Practitioner is exposed as JSON (or XML) resources over a REST API, with standard
  read and search operations.

MediBridge receives HL7 v2 ADT events and serves its records as FHIR R4 resources.
Diagrams of both flows are in [architecture.md](architecture.md#hl7-adt-processing).

## HL7 v2 ADT intake

### Endpoint

`POST /hl7/adt`, one message per request, requires a bearer token with the
`patients:write` permission (admin, clinician). Messages travel over HTTP; there is no
MLLP listener.

| Request header | Requirement |
|---|---|
| `Content-Type` | Must be `text/plain` (a `charset` parameter is allowed); anything else returns `415` |
| `Accept` | Optional. If it contains `application/hl7-v2`, the response is an HL7 ACK instead of JSON |

Segments may be separated by carriage returns (standard HL7) or line breaks.

### Supported messages

| Message | Effect |
|---|---|
| `ADT^A04` (register a patient) | Creates the patient and stores the MRN as an identifier, unless the MRN already exists |
| `ADT^A08` (update patient information) | Updates name, date of birth and gender of the patient with that MRN |

Any other message type is rejected.

### Validation and field mapping

The body must be valid UTF-8. The message must start with an `MSH` segment and contain
exactly one `MSH` and one `PID` segment. Segments end with a carriage return or a line
break. Every segment name must be an upper-case letter followed by two upper-case
letters or digits. Segments other than `MSH` and `PID` are not read.

| Field | Used for | Rule |
|---|---|---|
| MSH-2 | Encoding characters | Must be `^~\&`; the field separator is `\|` |
| MSH-3, MSH-4 | Sending application and facility | Required, at most 227 characters; part of the duplicate key |
| MSH-9 | Message type | `ADT^A04` or `ADT^A08`, optionally followed by the message structure `^ADT_A01` |
| MSH-10 | Message control ID | Required, at most 199 characters; part of the duplicate key |
| MSH-12 | Version | **Checked**: must be exactly `2.5`. Missing, empty, malformed or any other version is rejected with AR (P4-M2). |
| PID-3 | MRN | Required, at most 100 characters. With one repetition, its ID number is used if its type (CX.5) is empty, `MR` or `PI` (case-sensitive; the type is not stored, so `PI` 1234 and `MR` 1234 are the same patient); with several, exactly one distinct ID number must have type `MR` (CX.5), otherwise the message is rejected. Stored under the system of the sender's [namespace](#patient-identity); PID-3.4 is checked against the sender's configuration; other identifiers are not stored |
| PID-5 | Name | `family^given` of the first repetition, both required, at most 100 characters each. The surname is the first subcomponent of `family`; later components are not stored |
| PID-7 | Date of birth | Exactly `YYYYMMDD`, a real date (no time component) and not in the future |
| PID-8 | Gender | First component. `M`, `F`, `O` → `male`, `female`, `other`; `U`, `A`, `N` and `""` → `unknown` (case-insensitive); any other value is rejected. Empty or omitted: see below |

**Escape sequences.** In the MRN and name, `\F\`, `\S\`, `\T\`, `\R\` and `\E\` are decoded.
Any other or unterminated escape sequence, an unescaped subcomponent separator in the MRN
or given name, and control characters are rejected rather than stored altered.

**Empty and null values.** An empty field means "not sent"; `""` means "delete". An
`ADT^A08` with an empty or omitted PID-8 keeps the stored gender, and one with `""` sets it to
`unknown`. An `ADT^A04` with an empty PID-8 stores `unknown`. `""` in a required field is
treated as missing.

### Patient identity

An MRN means something only within a namespace. Identity is the pair (system, value) in
`patient_identifiers`, unique by the `unique_patient_identifier` constraint.

| Concept | Where it lives |
|---|---|
| Internal patient identifier | `patients.id`; never taken from a message |
| External identifier value | `patient_identifiers.value`: the MRN from PID-3 |
| Identifier type | PID-3 CX.5 selects the MRN; only medical record numbers are stored |
| Namespace and FHIR `Identifier.system` | `identifier_namespaces`: a short code and an absolute URI |
| Assigning authority | PID-3.4, compared exactly with the value configured for the interface |
| Source interface | `hl7_interfaces`: sending application, sending facility, submitting account, namespace |
| Provenance | `hl7_messages` (sender and control ID), audit events, `identity_reconciliations` |

**Trust.** MSH-3, MSH-4 and PID-3.4 are claims anyone could type. A message is accepted only if an
operator has configured its sending application and facility **for the account that submits it**.
That configuration alone chooses the namespace. A stated PID-3.4 must equal the configured
authority; an empty one is accepted only if the interface allows it. Otherwise the answer is
HTTP 403 (`AR`), nothing is stored and an `hl7.source_refused` audit event is written. An unknown
sender and another account's sender are refused with the same words.

**Configuration** is done by an operator with database access, not through the API:

```
python hl7_sources.py --database medibridge add-namespace --code north \
    --system https://medibridge.example.org/mrn/north
python hl7_sources.py --database medibridge add-interface --application LAB --facility NORTH \
    --username north.feed --namespace north --assigning-authority NORTH
python hl7_sources.py --database medibridge list
```

In the Compose stack, prefix these with `docker compose run --rm -it api`. Several interfaces may
share a namespace when they really issue numbers from one register. A sender's namespace cannot be
changed in place; `deactivate-interface` stops a sender.

**Unscoped identifiers.** Identifiers recorded before namespaces have the system
`https://medibridge.example.org/mrn`. They are never assigned, ignored or merged automatically. A
message whose MRN exists unscoped, even beside a scoped record with the same value, or in the form
an earlier release stored it (undecoded, or another PID-3 repetition), is answered HTTP 409 (`AE`, "Patient identity requires
reconciliation before this can be applied."): no patient is created or changed, the message is not
recorded as processed, and an `hl7.reconciliation_required` audit event names the patient that holds
the value. Send it again after reconciliation.

**Held senders.** Matching stored text is not enough. An earlier release read the MRN as the first
component of the whole PID-3 field, so it may have stored another identifier type, several repetitions
as one text (`AN99~1001`) or an undecoded escape, and the same person's next message need not carry
that text at all. No rule derives it. So while unscoped identifiers remain, a message for an
MRN its namespace does not hold (an `ADT^A04` or an `ADT^A08`) gets the same HTTP 409, and nobody is
created. Known MRNs are processed normally.

The hold on a namespace ends in one of two ways:

- every unscoped identifier has been reconciled; or
- an operator records why **none of the unscoped identifiers held now belongs to a patient of that
  namespace's register**, whichever sender issued it. The question is about the register, not one
  sender: every interface of the namespace may then register. MediBridge cannot check the statement:
  if it is wrong, an existing patient can be registered a second time.

```
python hl7_sources.py --database medibridge confirm-legacy-review --namespace north \
    --reason "New register; none of its patients was ever sent to MediBridge."
python hl7_sources.py --database medibridge withdraw-legacy-review --namespace north
```

`add-namespace --no-legacy-identifiers "<reason>"` records the same when the namespace is declared. A
clearance covers only the identifiers that existed when it was recorded; unscoped identifiers written
later (by an older release during a rollback) hold the namespace again. A held message is audited as
`hl7.sender_held`. A new installation has no unscoped identifiers and holds nothing. The demonstration
seeders write unscoped identifiers, so on a seeded database a namespace is held until cleared.

**Reconciliation** (`identity:manage`, administrators):

| Request | Purpose |
|---|---|
| `GET /identity/unscoped-identifiers?value=` | Identifiers with no namespace, with their patient ids |
| `GET /identity/namespaces` | The declared namespaces |
| `POST /identity/identifiers/{id}/reconcile` | `{"namespace", "expected_system", "expected_value", "value", "reason"}`: move one identifier |
| `GET /identity/reconciliations` | Previous and new system and value, actor, time and reason of every move |

It moves an identifier, never a patient, and merges nothing. `expected_system` and `expected_value`
are what the caller last saw: if either has changed since, the request is refused (409). If the
namespace already holds the value the request is also refused: two records may describe one person,
which needs investigation outside this tool. The same request corrects an earlier wrong assignment.
An A08 cannot change an MRN.

**Before reconciling,** check the patient's audit history and the sender's records. Earlier releases
treated one MRN from two sources as one patient, so a record may hold another source's demographics;
moving its identifier does not separate them, and that source's next `ADT^A04` creates a new patient.
**`value` is the MRN as the source issues it today, confirmed with the source.** The stored text can
differ: an earlier release took the first component of PID-3, whatever its type, and did not decode
escapes. Entering the stored text when the source issues another MRN removes the protection, and the
next `ADT^A04` then creates a second patient. Where the
same value is held both scoped and unscoped and the request is refused, the MRN stays blocked until
someone resolves the records by hand: there is no merge tool. The `409` also tells a sender that the
value exists unscoped, possibly from another source.

### Interface credentials

An account token proves a user, who can also read patients. A **credential** proves one interface and
opens one route, `POST /hl7/interface/adt`, which behaves like `/hl7/adt` except that the JSON answer
carries no `patient_id`. No other route understands it.

```
Authorization: Interface <key id>.<secret>
```

An operator issues and revokes it:

```
python hl7_sources.py --database medibridge issue-credential --application LAB --facility NORTH --days 90
python hl7_sources.py --database medibridge revoke-credential --key-id <key id>
python hl7_sources.py --database medibridge require-credential --application LAB --facility NORTH
```

- The header value is printed once. Only a SHA-256 of the 32-byte random secret is stored.
- It lasts 1 to 365 days (90 by default). Two may be usable at once, so rotate by issuing the new one,
  switching the sender, then revoking the old one.
- It stops working when expired or revoked, or when the interface or its owning account is
  deactivated or the account loses `patients:write`. Every failure to authenticate is the same `401`,
  not an acknowledgment, and nothing is stored. A request already being received is checked again
  before anything is applied, and refused with `403`.
- **Revoke a leaked credential.** Deactivating its account or interface only pauses it: reactivating
  brings it back.
- The owning account is used for attribution, and audit events do not say whether a message came with
  a credential or an account token. An account that has ever had a credential takes no second interface.
- It reads nothing, but answers still tell the sender whether an MRN is known (`already_exists`, "MRN
  not found", `409`). Identity is per namespace: an interface sharing a namespace with another can
  update that one's patients.

**Moving an existing sender:** give it its own account if it shares one; issue a credential; point the
sender at `/hl7/interface/adt`; then `require-credential`, after which `/hl7/adt` refuses its messages
from account tokens with `403`. `allow-account-token` undoes that. The owning account's password still
works for everything its role allows: set it to a long random value and keep it from the sender.

### Processing and transactions

Validation happens before anything is written. Then one database transaction records
the message (sending application, facility and control ID in `hl7_messages`) and makes
the patient change. JSON results:

| Situation | Result | What is written |
|---|---|---|
| New A04, MRN not yet known | `{"status": "created", "patient_id": …, "mrn": …}` | Message record, patient, MRN identifier |
| New A04, MRN already registered | `{"status": "already_exists", "patient_id": …, "mrn": …}` | Message record only; the patient is not changed |
| New A08, MRN found | `{"status": "updated", "patient_id": …, "mrn": …}` | Message record, patient update |
| New A08, MRN not found (and the sender is not [held](#patient-identity)) | `400 {"detail": "Cannot update patient: MRN not found."}` | Nothing: the transaction is rolled back |
| Same sender and control ID as an earlier processed message, same content | `{"status": "duplicate", "mrn": …, "message_control_id": …}` | Nothing |
| Same sender and control ID, different content | `409 {"detail": "Message control ID was already used for a different message."}` | One `hl7.control_id_conflict` audit event; no patient or tracking change |
| Validation error | `400 {"detail": "<reason>"}` | No patient change |
| Unexpected processing error | `500` | No patient change: the transaction is rolled back |

Only successfully processed messages are recorded in `hl7_messages`, so a corrected message can be
resent with the same control ID after a failure. The table above is about patient data and duplicate
tracking; what the [message store](#message-store) keeps is described separately.

**Duplicates and conflicts.** "Same content" means the same SHA-256 over the segments,
ignoring what a sender may change when it rebuilds a message: line endings, MSH-7, EVN-2,
the message structure in MSH-9 and trailing empty fields. Any other difference, including
one in a segment MediBridge does not read, is a conflict, which the sender must resolve by
issuing a new control ID. Rows recorded before
schema revision 0004, and rows written by the synthetic dataset seeder, have no digest, so a reused control ID on them is still answered as a
duplicate. The digest is stored in `hl7_messages.payload_sha256` and no API returns it. The
message itself is kept only as described under [payload retention](#payload-retention).

**Delivery guarantee.** A message is applied at most once for each sender and control ID,
and its tracking row and patient change commit together. A sender that receives no response
can resend the same message: it is applied if the first attempt did not commit and answered
as a duplicate if it did. This covers this database only, not delivery to other systems.

A patient created or changed by a message records
one `patient.create` or `patient.update` audit event in the same transaction.

Identity is the pair (system, value) described under [Patient identity](#patient-identity).

Two A04 messages for the same MRN with different control IDs can be processed at the same
time. Which path the second one takes depends on timing:

- If the first registration has committed before the second looks up the MRN, the second
  takes the normal sequential path and returns `already_exists`.
- If both look up the MRN before either commits, the second waits on the uniqueness
  constraint until the first commits. Its own patient row is then rolled back inside a
  savepoint, it returns `already_exists` for the first patient, and its message is still
  recorded. With `Accept: application/hl7-v2` the response is an `AA` acknowledgment for its
  own control ID. If the first registration rolls back instead, the second creates the
  patient.

Both paths give the same result: one patient, one identifier and both messages recorded.
The recovery relies on PostgreSQL's default READ COMMITTED isolation, which MediBridge does
not change. Under REPEATABLE READ or SERIALIZABLE the waiting registration may not see the
first patient and fails with the original `UniqueViolation` instead. Other database errors
are not converted and fail as before. A08 updates are unchanged.

### Acknowledgments

When the client sends `Accept: application/hl7-v2`, the response has content type
`application/hl7-v2` and an ACK body:

| Code | Meaning | HTTP status | When |
|---|---|---|---|
| `AA` | Application accept | 200 | Created, already exists, updated, or duplicate |
| `AR` | Application reject | 409 | Control ID already used for different content |
| `AR` | Application reject | 403 | The sender is not configured for this account, or names another assigning authority |
| `AE` | Application error | 409 | The MRN needs reconciliation; nothing was recorded |
| `AR` | Application reject | 400 | Rejections of a message whose structure was parsed (encoding characters, message type, MSH-12 version, PID fields, sender fields, unknown MRN for A08), with the reason in MSA-3 |
| `AE` | Application error | 500 | Unexpected processing errors, with the text `Internal application processing error` |
| `AE` | Application error | 503 | The database became temporarily unavailable after the request was authenticated, and nothing was committed: `Service temporarily unavailable`, with `Retry-After`. The sender may resend |

These are original-mode acknowledgments, returned in the HTTP response after processing.
The use of `AR` and `AE` is this project's own policy. Enhanced mode (commit
acknowledgments, MSH-15 and MSH-16) is not supported.

Authentication reads the account from the database before the message is looked at. If the
database is already unavailable then, the response is a JSON `503` with `Retry-After`, **not an
ACK**. A sender must decide whether to resend from the HTTP status, not from the body.

`AA` means the message was processed as described under `status`, not that every value in it
was stored: an `ADT^A04` for an existing MRN (`already_exists`) changes nothing.

If the message cannot be parsed at all (not UTF-8, no `MSH` segment, a missing control ID,
or not exactly one `PID` segment), the response is a JSON `400` even when an ACK was
requested.

The ACK's MSH segment names MediBridge as the sender, addresses the original sender
(MSH-3 and MSH-4), carries a new UUID as its control ID and declares version `2.5`
regardless of the incoming version. MSA-2 echoes the original control ID.

### Message store

Schema revision 0006 keeps a record of what was received, including what was refused. It holds
**metadata only**: sender fields, control ID, message type, a SHA-256 and size of the body, status, a
fixed error code, attempt count, times and a correlation ID. The message itself is kept only as [payload retention](#payload-retention) describes.

One record stands for one account, sender, control ID and content. A redelivery counts on the same
record. The record is committed **before** processing starts.

| Status | Meaning | Sending it again |
|---|---|---|
| `received` | The latest delivery has no outcome: processing is running or was interrupted. Not a claim of success | Safe; processes it |
| `processed` | The patient change (or the decision that none was needed) committed together with this status. Final | Answered as a duplicate, while the sender is still configured |
| `rejected` | Invalid, unsupported or not allowed | Succeeds only if what it depended on changed |
| `quarantined` | Needs a person: identity reconciliation, a reused control ID, or a held older update | Processed after reconciliation; the other two need a new message |
| `failed` | Processing did not complete | Safe; processes it |

The store records no delivery to another system, because there is none.

Outcome of each delivery:

| Outcome | HTTP, ACK | Status, error code |
|---|---|---|
| Created, updated, already exists, duplicate | 200, `AA` | `processed` (`already_exists`, `duplicate` as error code) |
| Control ID reused for different content | 409, `AR` | `quarantined`, `control_id_conflict` |
| Identity needs reconciliation | 409, `AE` | `quarantined`, `reconciliation_required` |
| Update not shown to be newer, ordering on | 409, `AE` | `quarantined`, `stale_update` |
| Sender not configured or wrong authority | 403, `AR` | `rejected`, `source_not_authorized` |
| Unknown MRN for A08 | 400, `AR` | `rejected`, `unknown_patient` |
| MSH-2, message type or version not supported | 400, `AR` (JSON if unparsed) | `rejected`, `unsupported_profile` |
| Other validation error | 400, `AR` (JSON if unparsed) | `rejected`, `invalid_message` |
| Body not UTF-8 | 400, JSON | `rejected`, `invalid_encoding` |
| Database unavailable | 503, `AE` or JSON | `failed`, `database_unavailable`, if it can still be written |
| Unexpected error | 500, `AE` or plain | `failed`, `processing_error`, if it can still be written |

**What leaves no record:** requests that fail authentication or authorization, have the wrong content
type, or exceed the size limit, and anything received while the database cannot be written. If the
record cannot be committed, nothing is applied and no success is answered. Recording a refusal is best
effort: the sender's answer does not depend on it.

One exception: if the connection is lost while the patient change is committing, the answer can be 500
although it committed. The record then reads `processed`, and a resend is a duplicate.

**Lost responses.** A sender that gets no answer resends the same message. If the first attempt
committed, the resend is answered as a duplicate; if not, it is processed. Either way the change is
applied once.

**Reading it.** `GET /hl7/inbound` (filter `status`) lists records without control ID or digest;
`GET /hl7/inbound/{id}` adds the control ID and up to 20 attempts. Neither returns the digest. Both are admin only.

**Limits and retention.** Rejected records are capped at 1,000 per account, those refused longest
ago removed first. Unresolved ones are
capped by the [intake limits](#intake-limits); `processed` ones grow with the messages applied.
Nothing expires by itself; an operator removes old records with
`python hl7_sources.py --database NAME purge-messages --older-than-days N`, which is audited. It
removes `processed` and `rejected` records; add `--include-unresolved` for the others. It works in
batches and skips records in use, so run it again if old ones remain. Duplicate
detection does not use the store, so purging changes no processing.

**Not provided: replay.** Recovery is the sender resending. A retry (the sender resends the same
content), reprocessing (MediBridge reapplying a stored message, not built) and a new event (a new
control ID) are different things. A retained payload is for investigation only.

**Event order.** Messages are applied in arrival order. By default a late or resent `ADT^A08`,
including one that waited in `quarantined` or `failed`, can overwrite a newer update: nothing says a
sender's clock can be compared. After a delayed resend, check the patient against the source.

For a sender whose MSH-7 has seconds and a UTC offset (`YYYYMMDDHHMMSS+ZZZZ`) and grows with the order
of its changes, an operator switches on ordering:
`python hl7_sources.py --database NAME require-event-order --application A --facility F`. Then an
`ADT^A08` that would change the record is held (`409`, `AE`, `quarantined` as `stale_update`, audit
`hl7.update_held`) unless its MSH-7 is later than the newest one applied from that interface for that
patient. It is also held when MSH-7 is missing, lacks seconds or an offset, or is more than 10
minutes ahead of the server, and so is an `ADT^A04` that would create a patient with such an MSH-7.
The MSH-7 judged is the one the message carried when first received, so resending it rebuilt with a
new time changes nothing. That memory is its message record, so it is forgotten when the record goes:
`purge-messages` (rejected records; with `--include-unresolved` held ones too) and the cap on rejected
records per account. A delivery that got no record (failed authentication, database down) is not
remembered, and for a record made before this revision the first delivery after it is the one kept.

- **A retransmission** has the same control ID and content, so it is answered as a duplicate before
  any time is compared. **A correction** is a new message with a new control ID and a later MSH-7.
- **Recovery:** no command releases a held message. Correct it at the source and send it as a new
  message. After a sender's clock ran ahead, `reset-event-order` forgets the times of **all** that
  sender's patients, and each one's next update applies whatever its age, including an unchanged
  resend of a held one: stop the sender's retry queue first. A message held only for being ahead
  applies if resent once the server's clock has passed it.
- **Before switching on:** two changes in the same second cannot be ordered, so the second is held.
  Order is per patient, not per field: a newer update that left a field empty still holds an older one
  that fills it. Deleting a patient forgets its times.
- **Not covered:** two interfaces sharing a namespace are not compared, so either can overwrite the
  other; edits made through the API are not ordered; a sender that stamps a new MSH-7 and control ID
  on an old change looks new, and so does a held control ID resent with a new time and any other
  difference in content; and nothing is known about messages applied before this revision or by a
  previous release, so check affected patients after a rollback. Usable times applied while ordering
  is off are remembered; an update without one leaves no trace, so check affected patients after
  switching back on. A registration answered `already_exists` with different demographics changes neither
  the record nor its time.

### Intake metrics

With `METRICS_ENABLED=1` (set by `compose.observability.yaml`), `GET /metrics` on the API serves the
Prometheus text format. It has no authentication, so it must stay on an internal network; the web
proxy answers 404 for `/api/metrics`.

| Metric | Meaning |
|---|---|
| `medibridge_hl7_received_total` | Receipts committed. Not a count of successes |
| `medibridge_hl7_outcomes_total{outcome}` | How each authenticated delivery that reached intake ended (not `413`, `415`, the general `429` or a failed authentication): `created`, `updated`, `already_exists`, `duplicate`, `conflict`, `rate_limited`, `backlogged`, or the refusal's code |
| `medibridge_hl7_intake_seconds` | Time from the body being read to the outcome |
| `medibridge_hl7_credential_refused_total` | Failed interface authentication |
| `medibridge_hl7_unresolved_records{status}` | Records `received`, `quarantined` or `failed` now; left out if the database cannot answer |

Counters are per API process and start at zero with it. No label or value holds an identifier, a
sender field, a user or message content. Retention removals are in the audit log, not here.

### Intake limits

| Limit | Default | Setting | Answer |
|---|---|---|---|
| Messages per minute for one sending account | 120 | `HL7_MESSAGES_PER_MINUTE` | 429, `AE`, `Retry-After` |
| Unresolved records (`received`, `quarantined`, `failed`) for one account | 5,000 | `HL7_UNRESOLVED_LIMIT` | 503, `AE`, `Retry-After: 300` |

- Neither refusal stores or applies anything, and neither is an acceptance: keep the message and send
  it again. Interfaces that share an account share its limits.
- At the backlog limit a message already recorded can still be resent. A reused control ID or a held
  older update never resolves by resending. An operator frees room for one sender with
  `purge-messages --include-unresolved --older-than-days 0 --application A --facility F`, or raises the
  limit and restarts. Interfaces sharing the account are purged one at a time. Purging forgets those records, including the first times that
  [event ordering](#message-store) relies on for held messages.
- A refused message has no record, so with ordering on a later resend with a new MSH-7 is judged by
  that time, and with ordering off a late retry can overwrite a newer update. Resend unchanged and in
  the original order.
- The rate is kept in the API process: it is per process and empties on restart. The general limit
  per client address and the 1 MiB body limit still apply. Unauthenticated requests store nothing.
- `processed` records have no cap: purge them by age. Rejected records are capped at 1,000 per
  account.

### Payload retention

For synthetic data only. A message is stored as received, in `hl7_inbound_payloads`, apart from its
record, when it is first received from an account with an active interface for the sender it names.
Nothing is kept for an unauthenticated request, a body over the size limit or not UTF-8, an account
with no such interface, or a redelivery. A payload is removed again if the sender turns out not to be
allowed (another assigning authority, a required or revoked credential); if recording that fails, it
stays until it expires.

| Setting | Default outside production | Production default | Allowed |
|---|---|---|---|
| `HL7_PAYLOAD_DAYS` | 30 | 0 (keep nothing) | 0 to 90 |
| `HL7_REJECTED_PAYLOAD_DAYS` | 7 | 0 | 0 to 7, never longer than the above |
| `HL7_PAYLOAD_STORAGE_MB` | 256 | 256 | 1 to 10240 |
| `HL7_PAYLOAD_ACCOUNT_MB` | 64 | 64 | 1 to 10240 |

The Compose stack runs in production mode, so set `HL7_PAYLOAD_DAYS` there to keep payloads.

- **Age** counts from the first receipt, and both periods are fixed then: changing a setting does not
  change stored payloads. `rejected` ones use the shorter period (0 removes them at once); all
  others, including `quarantined` and `failed`, use the longer one and then go, resolved or not.
- **Removal.** Each arriving message removes up to 100 expired payloads. `purge-payloads --reason`
  removes all expired ones, and with `--all` every payload. An idle system keeps expired rows until
  one of those happens, but no command returns them. Removal is not erasure: deleted rows remain on
  disk until vacuumed, in the write-ahead log and in backups, and a restored backup brings them back.
- **Limits.** Each payload counts at least 4 KiB. When a limit is reached, or storing fails, the
  message is processed and acknowledged as usual and its payload is not kept (a warning is logged).
  A failure to shorten a rejected payload's period likewise leaves it until the longer one.
  Concurrent messages can pass a limit slightly. Each receipt adds up the stored sizes, so a large
  limit slows intake.
- **Access.** No route returns a payload. An operator with the application's database settings runs
  `python hl7_sources.py --database NAME show-payload --message-id ID --reason "..."`, which commits
  an audit event before printing, with control characters escaped (`--raw` prints the exact bytes);
  `delete-payload` takes the ID and reason. The audit event records no operating-system user. Keep
  patient data out of the reason.
- **Deleting** a payload, or its expiry, changes no processing: duplicate detection and the records
  stay. A deleted payload is not stored again while its record exists; after the record is purged, a resent
  message is new to the store. `purge-messages` and the cap on
  rejected records remove a record and its payload together.

### Compatibility with the previous release

What changed on 2026-12-26 for a sender of the previous release (`main` at `37f1da6`).
`tests/test_hl7_compatibility.py` holds an input for most rows, with the outcome observed by
running the previous parser on it.

| Input | Previous release | Now |
|---|---|---|
| `ADT^A04^ADT_A01`, `ADT^A08^ADT_A01` | Refused | Accepted |
| PID ending at PID-7 | Refused | Accepted; sex not sent |
| Several PID-3 identifiers | The first was used as MRN | The one distinct `MR` value, or refused |
| One PID-3 identifier typed other than `MR` or `PI` (for example `SS`) | Used as MRN | Refused |
| `\F\ \S\ \T\ \R\ \E\` | Stored literally | Decoded |
| Other or unterminated escape sequences | Stored literally | Refused |
| Unescaped `&` in the MRN or given name | Stored literally | Refused (trailing `&` in a given name is ignored) |
| Repeated PID-5; surname with subcomponents | Part of the repeat or the subcomponents stored | First repetition, first surname subcomponent |
| `""` as MRN, family or given name | Stored as the two characters `""` | Refused |
| PID-8 empty | Stored `unknown`, also on `A08` | Not sent: `A08` keeps the stored value |
| PID-8 `""` | Stored `unknown` | Stored `unknown` (explicit null) |
| PID-8 with components (`F^Female`) or spaces | Stored `unknown` | First component: `female`, `male` and so on |
| PID-8 unrecognized (`X`, `Female`) | Stored `unknown` | Refused |
| MSH-2 other than `^~\&` | Accepted | Refused |
| Date of birth in the future (more than one day) | Accepted | Refused |
| Name or MRN over 100 characters | Database error | Refused |
| Sender over 227 or control ID over 199 characters | Accepted or database error | Refused |
| Control characters in a value | Accepted | Refused |
| Body that is not UTF-8 | Bad bytes replaced and processed | Refused |
| U+2028 or a vertical tab inside a field | Split the segment, so refused | No longer splits it: U+2028 is kept; a vertical tab is refused in the MRN or a name |
| Unsupported message type or MSH-2, ACK requested | JSON `400` | `AR` |
| Database outage after authentication, ACK requested | `AE`, HTTP 500 | `AE`, HTTP 503 |
| Recorded sender and control ID, different content | Answered as a duplicate (success) | Refused: HTTP 409, `AR` |

A missing or empty field never erases a stored value: names, date of birth and MRN are required,
and an empty PID-8 is not applied.

### Example: ADT^A04 registration

A synthetic registration message (save it as `adt-a04.hl7`; see
[api.md](api.md#hl7-adt-intake) for the request):

```text
MSH|^~\&|SYN_REG|SYN_CLINIC|MEDIBRIDGE|MEDIBRIDGE|20261121090000||ADT^A04|SYN-MSG-0001|P|2.5
EVN|A04|20261121090000
PID|1||SYN-000123^^^SYN_CLINIC^MR||Example^Riley||19900215|U
```

JSON response: `{"status": "created", "patient_id": 43, "mrn": "SYN-000123"}`.

With `Accept: application/hl7-v2`, the response is an ACK like this (timestamp and ACK
control ID vary; segments are separated by carriage returns):

```text
MSH|^~\&|MediBridge|Integration|SYN_REG|SYN_CLINIC|20261121150000||ACK^A04|<uuid>|P|2.5
MSA|AA|SYN-MSG-0001
```

Sending the same message again returns `"status": "duplicate"` (or `AA`). An `ADT^A08`
for MRN `SYN-000123` with a new control ID updates Riley Example's name, date of birth
or gender.

## FHIR R4

### Scope

- FHIR version **4.0.1** (R4), JSON only.
- Read and search for **Patient**, **Practitioner** and **PractitionerRole**, plus the
  public **CapabilityStatement** at `GET /fhir/metadata`.
- No create, update or delete through FHIR, and no other resource types (for example
  there is no Appointment resource).

| Endpoint | Permission | Response content type |
|---|---|---|
| `GET /fhir/metadata` | Public | `application/fhir+json` |
| `GET /fhir/Patient/{patient_id}`, `GET /fhir/Patient` | `patients:read` | `application/fhir+json` |
| `GET /fhir/Practitioner/{practitioner_id}`, `GET /fhir/Practitioner` | `providers:read` | `application/fhir+json` |
| `GET /fhir/PractitionerRole/{role_id}`, `GET /fhir/PractitionerRole` | `providers:read` | `application/fhir+json` |

The CapabilityStatement's `software.version` (`0.1.0`) and `date` are declared constants in
`routers/fhir.py`, pinned by `tests/test_main.py`. They are not derived from a release
identifier, and the statement describes the implemented subset only.
The CapabilityStatement lists `application/fhir+json` as its format, and the metadata and
Patient endpoints respond with that same type. JSON bodies are unchanged; only the
`Content-Type` header was corrected.

### Resource mapping

| Resource | Source | Elements |
|---|---|---|
| Patient | `patients`, `patient_identifiers` | `id`; `name` (official, family and given); `gender`; `birthDate`; `identifier` (system and value, when the patient has identifiers, such as HL7 MRNs) |
| Practitioner | `providers` | `id`; `name` (official); `telecom` email and phone when present |
| PractitionerRole | `providers` | `id` (the provider's ID: one role per provider); `practitioner` reference `Practitioner/{id}`; `specialty` as text |

### Search and pagination

| Resource | Parameters |
|---|---|
| Patient | `family`, `given` (case-insensitive prefix match); `identifier` as `value` or `system\|value` (exact match) |
| Practitioner | `family`, `given` (case-insensitive prefix match) |
| PractitionerRole | `specialty` (case-insensitive prefix match on the specialty text, not FHIR token matching) |
| All | `_count` 1 to 100 (default 10); `_offset` 0 or more (default 0) |

Several parameters combine with AND. Results are ordered by ID. Searches return a
`searchset` Bundle with `total` (all matches), one `entry` per resource with an absolute
`fullUrl`, and `link` entries `self`, `next` (when more results exist) and `previous`
(when `_offset` > 0). The link URLs are **relative** (path and query only).

Example: `GET /fhir/Patient?family=Exam&_count=2` (abbreviated):

```json
{
  "resourceType": "Bundle",
  "type": "searchset",
  "total": 3,
  "link": [
    {"relation": "self", "url": "/fhir/Patient?family=Exam&_count=2&_offset=0"},
    {"relation": "next", "url": "/fhir/Patient?family=Exam&_count=2&_offset=2"}
  ],
  "entry": [
    {
      "fullUrl": "http://localhost:8000/fhir/Patient/42",
      "resource": {
        "resourceType": "Patient",
        "id": "42",
        "name": [{"use": "official", "family": "Example", "given": ["Avery"]}],
        "gender": "female",
        "birthDate": "1985-03-14"
      }
    }
  ]
}
```

### Errors

| Situation | Response |
|---|---|
| Resource not found | `404` `OperationOutcome`, code `not-found`, for example `Patient not found` (`application/fhir+json`) |
| Invalid parameters (non-numeric ID, `_count` outside 1 to 100, negative `_offset`) | `422` `OperationOutcome`, code `invalid`, `Invalid FHIR request parameters` (`application/fhir+json`) |
| Missing or invalid token | `401` plain FastAPI JSON, not an `OperationOutcome` |
| Insufficient permission | `403` plain FastAPI JSON, not an `OperationOutcome` |

```json
{"resourceType": "OperationOutcome", "issue": [{"severity": "error", "code": "not-found", "diagnostics": "Patient not found"}]}
```

## Limitations

- **Configuration required (identity change).** Every HL7 sender must be configured with
  `hl7_sources.py` before its messages are accepted; an upgraded installation accepts none until
  then. See [Patient identity](#patient-identity).
- Any user with `patients:read` sees patients from every namespace: namespaces separate identity, not
  access.
- HL7 messages are accepted over HTTP only; there is no MLLP transport.
- Only `ADT^A04` and `ADT^A08`; other ADT events and message types are rejected.
- **Compatibility change (2026-12-26).** The MRN is now read by identifier type and with escapes
  decoded. A patient registered earlier from a repeating PID-3 or an escaped MRN may be stored
  under a different value. Since the identity change that does not register a second patient: a sender
  is [held](#patient-identity) until those identifiers are reconciled or an operator clears it. To find
  rows that need care: `SELECT patient_id, value FROM patient_identifiers WHERE
  system = 'https://medibridge.example.org/mrn' AND (position('~' in value) > 0 OR position(chr(92) in value) > 0 OR position('&' in value) > 0);`
  The rows are candidates: a correctly decoded value can contain these characters too. A value taken from the first of several repetitions cannot be found this way.
- **Newly refused, accepted or read differently (2026-12-26).** See
  [Compatibility with the previous release](#compatibility-with-the-previous-release).
- `GET /hl7/messages` filters accept sender values up to 100 characters; intake accepts 227.
- MSH-11 (processing ID), MSH-18 (character set), `EVN` and `PV1` are not read. A training
  or test message is applied like a production one, and no visit information is kept.
- Messages are applied in arrival order. A late `ADT^A08` can overwrite a newer update unless its interface has [ordering](#message-store) on.
- MSH-12 must be exactly `2.5` (P4-M2). ACKs always declare version `2.5`.
- **Compatibility change (P4-M2).** Messages that were previously accepted with another MSH-12
  value, or with none, are now rejected with HTTP 400 and an AR acknowledgement. Senders that
  use 2.3, 2.4 or 2.5.1 must send `2.5` to be accepted. Other versions are not accepted without
  a separate, approved policy change.
- The version check runs before patient writes and before processed-message tracking, so a
  rejected message creates nothing, and a corrected resend is processed normally.
- Existing segment handling strips surrounding whitespace from each segment line, as it does for
  every field. A trailing space at the end of the MSH line is therefore removed before the check.
  Leading whitespace is rejected.
- This is a local version policy for the implemented ADT A04/A08 subset, not HL7 v2 conformance.
- FHIR is JSON only, read and search only, for three resource types.

- Bundle `link` URLs are relative.
- Authentication and authorization errors on FHIR endpoints are plain JSON, not
  `OperationOutcome`.
- No HL7 or FHIR validator has been run against these interfaces.
- No integration testing with live hospital or EHR systems.

## Synthetic interoperability demonstration

`tests/test_interoperability_demo.py` runs one synthetic workflow across the HL7 intake, FHIR and
integration-activity surfaces. It uses only synthetic names, identifiers and dates, and the
disposable test database. It does not use application data or external systems.

**What it demonstrates**

1. An HL7 v2.5 ADT A04 registration is acknowledged with AA. The ACK carries the message control ID.
2. The registered patient is found with FHIR search (`GET /fhir/Patient?family=...`) and read.
3. The FHIR demographics and the MRN identifier match the HL7 message.
4. An HL7 v2.5 ADT A08 update changes the FHIR representation. The patient's id and MRN stay the same.
5. An identical replay of the A08 and the A04 is reported as `duplicate`, and the FHIR resource is unchanged.
6. A message with MSH-12 `2.4` is rejected with HTTP 400 and an AR. It creates no patient and no tracking
   row. The corrected message with the same control ID is then processed.
7. The administrator activity endpoint lists three processed messages, with exactly the six approved
   fields. It contains no control IDs, MRNs, names or raw segments.
8. Only administrators can read the activity endpoint. Clinicians, schedulers and viewers get 403, and an
   anonymous request gets 401.

**How to run it**

Run it from the repository root with the test configuration in `.env.test`, as described in
[development-and-testing.md](development-and-testing.md):

    python -m pytest tests/test_interoperability_demo.py

The test creates and drops its own disposable database. It does not connect to any other database.

**Expected results**

- The scenario passes: five tests in the module.
- Each run starts from an empty database, so the scenario does not depend on existing records.

**What it does not demonstrate**

- Rejected messages are never reported as processed. The demonstration does not cover the
  [message store](#message-store), payload retention, event ordering, intake limits or metrics.
- HL7 tracking records processed messages only.
- Only version 2.5 is accepted, and the message types are ADT A04 and A08 only.
- The sender application and facility, which are externally supplied and may be sensitive, appear in
  the administrator activity view. Query strings and validation responses may echo filter values, and
  access logs are not sanitized by this application.
- This is not HL7 v2 or FHIR R4 conformance testing, and no external validator is used.
- It is not a production integration, and the demonstration data is synthetic.

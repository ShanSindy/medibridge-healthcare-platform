# ADR 0006: Source-scoped patient identity and durable message processing

**Status:** accepted as an architecture direction (maintainer decision, 2026-12-27). Nothing in this record
is implemented by it, and the details marked "to be validated" are proposals until the implementing change
has been reviewed.

| Accepted | To be validated during implementation |
|---|---|
| The 2026-12-10 feature freeze is lifted for controlled, staged development | How trusted interface configuration names an assigning authority and namespace |
| Patient identifiers are scoped to a source | Schema, constraints and migration for identity and reconciliation |
| A sending application or facility is not assumed to be an assigning authority | The HTTP status, acknowledgment code and wording of each outcome |
| Unscoped identifiers are not assigned a source automatically, ignored or merged | Message statuses, retention periods and payload access |
| An ambiguous identifier stops patient creation and change, with a reconciliation-required outcome | The ordering rule for late updates |
| Reconciliation is authorized and records previous state, actor, time and reason | Outbox leases, retry schedule and dead-letter handling |
| Scoped identity and a message store come first; an outbox only once both are reviewed and stable | |
| No Kafka, RabbitMQ or Redis in this phase | |

**Implementation (in review):** decision 1 is implemented by revision `0005_source_identity`, and the
metadata part of decision 2 by `0006_hl7_message_store`. They differ from the proposal below in two
places: `quarantined` is used for identity and control ID conflicts only (there is no automatic retry
or attempt limit), and nothing replays. See [interoperability.md](../interoperability.md#message-store).

## Context

The HL7 path today is one synchronous request: parse, validate, write the patient and a tracking row in one
transaction, answer. That is simple and atomic, and it has these limits.

1. **Identity is not scoped to a source.** Every MRN is stored under one system,
   `https://medibridge.example.org/mrn`, and PID-3.4 (assigning authority) is ignored. If facility A
   registers MRN `123` and facility B later sends `ADT^A08` for its own MRN `123`, A's patient is
   overwritten. An `ADT^A04` from B reports `already_exists` and returns A's patient. This is the most
   serious open defect.
2. **Rejected and failed messages leave no record**, so they cannot be investigated or replayed.
3. **The sender holds the only copy** of a message until it is processed.
4. **Order is arrival order.** A late update can overwrite a newer one. Revision 0009 adds an opt-in
   check, per interface, that holds one.
5. **There is no destination.** Nothing is transformed, routed or delivered onward, so retry, dead-letter
   and delivery states would have nothing to act on.

## Decision 1: scope identifiers to a trusted source

Accepted:

- An identifier is a value within a namespace. Identical values in different namespaces are different
  identifiers.
- No automatic matching or merging on name, date of birth or matching identifier text.
- A sending application or facility is not assumed to be an assigning authority.
- Identifiers already stored without a source stay as they are. A message whose value exists only unscoped
  gets a reconciliation-required outcome, never success: it is not applied, and no second patient is created
  for it, until an authorized person reconciles the identifier, with the previous state, actor, time and
  reason recorded.

To be validated:

- The namespace comes from configuration an operator controls, bound to the authenticated sender. Message
  fields (MSH-3, MSH-4, PID-3.4) are claims checked against that configuration; they do not by themselves
  choose a namespace.
- Each namespace has its own identifier system URI, which is what FHIR `Patient.identifier.system` reports.

| Alternative for unscoped identifiers | Why not |
|---|---|
| Backfill them with one configured source | Wrong wherever more than one source already contributed |
| Ignore them | A scoped `ADT^A04` creates a duplicate patient |

A rejection can be repaired; an update applied to the wrong patient may not be noticed. The cost is that
previously registered patients cannot be updated over HL7 until reconciled.

## Decision 2: an inbound message store in PostgreSQL

Proposed: record authenticated, size-bounded messages before processing them: source, control ID, type, digest, status,
attempt count, error class and timestamps, with one history row per status change.

| Status | Meaning | Next |
|---|---|---|
| `received` | Committed, not yet processed | `processed`, `rejected`, `failed` |
| `rejected` | Invalid or unsupported; resending it unchanged cannot succeed | none |
| `failed` | A processing error that may be temporary | `processed`, `quarantined` |
| `quarantined` | Attempts exhausted, or identity conflict; needs a person | `received` (authorized replay) |
| `processed` | The patient change committed with this status | none |

- Processing stays synchronous at first, so `AA` still means the change committed.
- Replay needs the original bytes. Raw payloads would go in a separate table with their own permission,
  audited reads, no logging, and a fixed retention period. Storing them is a new privacy exposure; with
  only metadata, investigation works but replay does not. Revision 0008 adds that restricted store for
  synthetic data; replay is not built.
- Replay runs the same idempotent path as a first delivery and cannot edit the payload.

## Decision 3: a synthetic destination before retries

Add one synthetic consumer with a transactional outbox: the outbox row is written with the patient change,
a worker claims rows with `FOR UPDATE SKIP LOCKED` under a lease, and delivery is retried with bounded
exponential backoff and jitter, then dead-lettered. Delivery is at least once; the consumer must
deduplicate. `delivered` requires the destination's acknowledgment.

## Queue technology

| Option | For | Against |
|---|---|---|
| **PostgreSQL** (recommended) | Same transaction as the data, so no dual write; no new service; existing backup and tests | Polling; throughput is bounded by the database and has not been measured here |
| Redis Streams | Low latency | A second store to keep consistent and to persist safely |
| RabbitMQ | Mature acknowledgment and dead-lettering | A second service; still needs an outbox |
| Kafka | Replayable log, high throughput | Far beyond this workload; still needs an outbox |

No new infrastructure unless a measurement shows PostgreSQL is not enough.

## Target and order of work

```mermaid
flowchart LR
  src["Synthetic source"] --> gw["POST /hl7/adt"]
  gw --> store[("Message store")]
  store --> proc["Validate and apply"]
  proc --> db[("Patients, identifiers")]
  proc --> outbox[("Outbox")]
  outbox --> worker["Worker"]
  worker --> dest["Synthetic destination"]
  store -. investigate, replay .-> ops["Operator view"]
```

1. Source-scoped identity (decision 1).
2. Message store and status history, metadata only; monitoring view over it.
3. Payload retention and authorized replay.
4. Outbox, worker and synthetic destination.
5. Message-ordering rule (EVN-6 or MSH-7), further ADT events with an Encounter model, then FHIR Encounter.

MLLP is left out until there is a use for it; it adds a second unauthenticated network surface.

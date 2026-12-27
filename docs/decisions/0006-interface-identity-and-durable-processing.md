# ADR 0006: Source-scoped patient identity and durable message processing

**Status:** proposed (2026-12-26). Nothing in this record is implemented. It reopens application feature
work that the roadmap froze on 2026-12-10, so accepting it is also a decision to lift that freeze.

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
4. **Order is arrival order.** A late update can overwrite a newer one.
5. **There is no destination.** Nothing is transformed, routed or delivered onward, so retry, dead-letter
   and delivery states would have nothing to act on.

## Decision 1: scope identifiers by assigning authority

Recommended:

- The authority is PID-3.4 (namespace ID, else universal ID) of the chosen identifier; when PID-3.4 is
  empty, the sending facility (MSH-4). Values are compared exactly.
- The identifier system becomes `https://medibridge.example.org/mrn/<percent-encoded authority>`.
- No automatic matching or merging on name or date of birth.

Open question: what to do with identifiers already stored without an authority.

| Option | Effect | Risk |
|---|---|---|
| **A. Refuse and investigate** (recommended) | A scoped message whose value exists only unscoped is rejected | Previously registered patients cannot be updated over HL7 until someone assigns their authority, which needs a reconciliation tool |
| B. Backfill with one configured authority | Existing rows are moved to that authority by a migration | Wrong wherever more than one facility already contributed |
| C. Ignore unscoped rows | A scoped `ADT^A04` creates a new patient | Duplicate patient records |

A duplicate or a rejection can be repaired; an update applied to the wrong patient may not be noticed.
This changes the FHIR `Patient.identifier.system` value and the synthetic data generators, so it needs
approval before work starts.

## Decision 2: an inbound message store in PostgreSQL

Record every authenticated message before processing it: source, control ID, type, digest, status,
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
  only metadata, investigation works but replay does not.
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

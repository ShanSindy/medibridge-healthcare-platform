# 7. Access model, replay and outbound delivery

Date: 2026-12-27. Status: proposed.

## Access model: a shared clinical directory

MediBridge is **one authorized clinical directory**, not a multi-tenant platform.

- Every account with `patients:read` (admin, clinician, scheduler) can read every patient, through the
  API and FHIR.
- A namespace keeps two sources' identifiers apart. It restricts what a number means, not who may
  read a record, and it is not tenant isolation.
- A deployment that must keep one organization's patients from another's needs a separate
  MediBridge and database. Partial row filtering is not being added: an unfiltered route, search,
  dashboard count or FHIR reference would leak while appearing isolated.

### What a sender learns or can reach

| Channel | What it discloses |
|---|---|
| A sender using an account token | Whatever the account's role allows. `patients:write` roles also read every patient, so an HL7 feed's token or password can browse the directory |
| Acknowledgments and errors | Whether an MRN is known in the sender's namespace (`already_exists`, "MRN not found", `409` when a person must reconcile it). JSON answers to account tokens include the patient's record number |
| Shared namespace | Each interface in it can learn of and update the others' patients |
| Message metadata | Sender fields, control ID, status and times, to admins only (`integration:read`) |
| Timing | Not measured. A known and an unknown MRN take different code paths |

Dedicated interface credentials (proposed separately) narrow the first row to one intake route. They
do not remove the account behind the interface, whose password should be treated as sensitive.

## Replay: not built

A *retry* is the sender resending. *Reprocessing* would apply a rejected or held message again.
*Replay* would apply a processed one again. A *correction* is a new message from the source. Only
retry and correction exist.

Reprocessing needs all of the following, and should not be built before them:

1. Retained payloads with audited access and a fixed lifetime.
2. Event ordering that covers the message's sender. An opt-in check that holds older updates does not
   cover senders without a usable timestamp, or two interfaces sharing a namespace, and for those a
   reprocessed update could overwrite newer information.
3. Its own permission, held by no interface, and an audit record naming who and why.
4. The message applied through the same path as a delivery, under the sender's *current*
   authorization, namespace and reconciliation state; the original never edited.
5. One record per attempt, and a claim on the message so two requests, or a request and the sender's
   resend, cannot both apply it. A lost response must be answered from the record.
6. Refusal once the payload has expired. Retention is not extended for replay.

The first candidate is narrow: a held registration (`ADT^A04`) after reconciliation, which creates and
cannot overwrite. Until then, the sender resends.

## Outbound delivery: not built

No consumer needs MediBridge to send anything. When one does, ADR 0006's transactional outbox in
PostgreSQL remains the design: the outbox row commits with the patient change, delivery is at least
once, the consumer deduplicates, and `delivered` requires its acknowledgment. It needs, first:
reviewed source identity, interface authentication and processing; an ordering rule for events about
one patient; destination authentication; and bounded retries with a dead letter state that a person
can see. Kafka, RabbitMQ and Redis are not justified by any measurement.

## Consequences

Sources that must not see each other cannot share a deployment. Recovery from a failed or held message
depends on the sender. No integration downstream of MediBridge is possible yet.

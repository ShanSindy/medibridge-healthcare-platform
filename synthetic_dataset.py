"""
Deterministic generator for a large, entirely fictional MediBridge demonstration dataset.

Pure Python: no database, network or file access, and no dependency beyond the standard
library. The same (profile, seed, anchor, actor ids) always produces the same rows, on every
platform and Python version, because the generator uses its own small pseudo-random generator
instead of `random`. seed_synthetic_dataset.py loads the result into an authorized disposable
database; docs/synthetic-data.md describes what the data is and is not.

What the dataset contains, and why it is shaped this way:

- Patients, providers and appointments that follow what the backend's tables allow: an
  appointment's patient is registered before it, a provider's appointments never overlap, and
  statuses are `scheduled`, `completed` or `cancelled`. Past appointments are completed or
  cancelled, never still scheduled; future ones are scheduled or cancelled.
- Tracked HL7 messages, all with status `processed`. The backend records a message only when
  it was processed, so no `failed` message is generated even though the table would accept one.
- Audit events only for what the backend audits: successful writes to patients (REST and HL7),
  providers and appointments. Every audit event refers to a record that exists, was written
  after that record's own creation event, and carries `synthetic_dataset` in its details so it
  can never be mistaken for a record of real operations. The numbers of HL7 messages and audit
  events are linked: every registered-by-HL7 patient has a processed ADT^A04 message and a
  `patient.create` event with source `hl7`, and every audit event with source `hl7` has a
  tracked message of the same type within two seconds.
- Names, dates of birth and contact details are invented. E-mail addresses use the reserved
  domain example.org and phone numbers the reserved 555-01XX range. Medical record numbers
  start with "SYN-".

Nothing here models availability, working hours, referrals or clinical content: the backend
has no such concepts, so none are invented.
"""

import hashlib
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple

DATASET_ID = "medibridge-synthetic-v1"
MRN_SYSTEM = "https://medibridge.example.org/mrn"
MRN_PREFIX = "SYN-"
DEFAULT_SEED = 20261209

_MASK = (1 << 64) - 1
BUSINESS_START_HOUR = 13  # UTC; appointments run 13:00-21:00 UTC
BUSINESS_MINUTES = 480
HL7_APPLICATIONS = ("SYN_REGISTRATION", "SYN_ADMISSIONS", "SYN_ENTERPRISE_INDEX")
HL7_FACILITIES = ("SYN_NORTH_CLINIC", "SYN_SOUTH_CLINIC", "SYN_MAIN_HOSPITAL")
GENDERS = (("female", 495), ("male", 475), ("other", 15), ("unknown", 15))
AGE_BANDS = ((0, 17, 15), (18, 39, 28), (40, 64, 33), (65, 90, 24))  # (from, to, weight)

# (specialty, share of providers, visit minutes, patients seen, reasons)
# patients seen: "minors", "adults", "women" (adult women) or "any".
SPECIALTIES = (
    (
        "Family Medicine",
        12,
        20,
        "any",
        ("Annual check-up", "Follow-up visit", "Vaccination", "Lab review"),
    ),
    (
        "Internal Medicine",
        10,
        30,
        "adults",
        ("Annual check-up", "Medication review", "Follow-up visit", "Lab review"),
    ),
    (
        "Pediatrics",
        9,
        20,
        "minors",
        ("Well-child visit", "Vaccination", "Follow-up visit", "Growth check"),
    ),
    (
        "Cardiology",
        7,
        30,
        "adults",
        ("Blood pressure review", "Follow-up visit", "Consultation", "Test results"),
    ),
    (
        "Dermatology",
        7,
        20,
        "any",
        ("Skin check", "Follow-up visit", "Consultation", "Treatment review"),
    ),
    (
        "Endocrinology",
        5,
        30,
        "adults",
        ("Diabetes review", "Follow-up visit", "Consultation", "Test results"),
    ),
    ("Neurology", 5, 40, "any", ("Consultation", "Follow-up visit", "Assessment", "Test results")),
    (
        "Orthopedics",
        6,
        30,
        "any",
        ("Joint pain", "Follow-up visit", "Consultation", "Post-treatment review"),
    ),
    (
        "Obstetrics and Gynecology",
        6,
        30,
        "women",
        ("Routine visit", "Follow-up visit", "Consultation", "Screening"),
    ),
    (
        "Psychiatry",
        6,
        60,
        "adults",
        ("Initial assessment", "Follow-up visit", "Medication review", "Counselling"),
    ),
    (
        "Ophthalmology",
        5,
        20,
        "any",
        ("Eye examination", "Follow-up visit", "Consultation", "Vision check"),
    ),
    (
        "Gastroenterology",
        4,
        30,
        "adults",
        ("Consultation", "Follow-up visit", "Test results", "Screening"),
    ),
    (
        "Oncology",
        4,
        40,
        "adults",
        ("Consultation", "Follow-up visit", "Treatment review", "Test results"),
    ),
    (
        "Pulmonology",
        4,
        30,
        "adults",
        ("Breathing assessment", "Follow-up visit", "Consultation", "Test results"),
    ),
    ("Urology", 3, 20, "adults", ("Consultation", "Follow-up visit", "Test results", "Screening")),
)

FIRST_NAMES = (
    "Adaeze",
    "Aiden",
    "Amara",
    "Andre",
    "Anika",
    "Arjun",
    "Astrid",
    "Beatriz",
    "Bram",
    "Camila",
    "Carlos",
    "Chiara",
    "Cyrus",
    "Dalia",
    "Daniel",
    "Delia",
    "Dmitri",
    "Elena",
    "Eli",
    "Esme",
    "Farid",
    "Fiona",
    "Gabriel",
    "Greta",
    "Hana",
    "Hassan",
    "Ingrid",
    "Isaac",
    "Jamal",
    "Jana",
    "Joaquin",
    "Kaito",
    "Keira",
    "Lars",
    "Leila",
    "Liam",
    "Lucia",
    "Mateo",
    "Maya",
    "Mei",
    "Mira",
    "Nadia",
    "Nikhil",
    "Noor",
    "Olga",
    "Omar",
    "Priya",
    "Rafael",
    "Rhea",
    "Sana",
    "Santiago",
    "Sofia",
    "Soren",
    "Tariq",
    "Thea",
    "Tomas",
    "Uma",
    "Viktor",
    "Wen",
    "Yara",
    "Yusuf",
    "Zainab",
    "Zane",
    "Zoe",
    "Ayo",
    "Bianca",
    "Callum",
    "Dara",
    "Emeka",
    "Freya",
)
LAST_NAMES = (
    "Abernathy",
    "Adeyemi",
    "Alvarez",
    "Andersen",
    "Bergstrom",
    "Bianchi",
    "Castellano",
    "Chaudhry",
    "Coleridge",
    "Dasgupta",
    "Delacroix",
    "Dimitriou",
    "Eriksen",
    "Fairbanks",
    "Fontaine",
    "Gallagher",
    "Haddad",
    "Halvorsen",
    "Hartwell",
    "Ibrahim",
    "Ivanova",
    "Jankowski",
    "Kowalczyk",
    "Lindqvist",
    "Maldonado",
    "Marchetti",
    "Mbeki",
    "Nakamura",
    "Nwosu",
    "Okonkwo",
    "Oyelaran",
    "Pellegrino",
    "Quigley",
    "Radcliffe",
    "Ramanathan",
    "Rosenthal",
    "Salazar",
    "Sandoval",
    "Sorensen",
    "Tanaka",
    "Thackeray",
    "Underhill",
    "Vasconcelos",
    "Vukovic",
    "Whitlock",
    "Yamamoto",
    "Zielinski",
    "Achterberg",
    "Barzani",
    "Calloway",
    "Dunmore",
    "Esquivel",
    "Farrington",
    "Gutierrez",
    "Holloway",
    "Ishikawa",
    "Jovanovic",
    "Kerrigan",
    "Lombardi",
    "Montgomery",
    "Nikolaidis",
    "Ostrowski",
    "Pemberton",
    "Rasmussen",
    "Sinclair",
    "Tavares",
    "Underwood",
    "Valencia",
    "Winterbourne",
    "Xavier",
    "Yilmaz",
    "Zimmerman",
)


class Rng:
    """SplitMix64: small, fast and identical everywhere (unlike `random`, whose helper
    methods have changed between Python versions)."""

    def __init__(self, seed: int):
        self.state = seed & _MASK

    def next(self) -> int:
        self.state = (self.state + 0x9E3779B97F4A7C15) & _MASK
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK
        return z ^ (z >> 31)

    def below(self, n: int) -> int:
        return self.next() % n

    def between(self, low: int, high: int) -> int:
        """Inclusive on both ends."""
        return low + self.below(high - low + 1)

    def chance(self, per_mille: int) -> bool:
        return self.below(1000) < per_mille

    def pick(self, items):
        return items[self.below(len(items))]

    def shuffle(self, items: list) -> None:
        for i in range(len(items) - 1, 0, -1):
            j = self.below(i + 1)
            items[i], items[j] = items[j], items[i]


class Weighted:
    """Integer weights; draws are exact and reproducible (no floating point)."""

    def __init__(self, weights):
        self.cumulative = []
        total = 0
        for weight in weights:
            total += weight
            self.cumulative.append(total)
        self.total = total

    def draw(self, rng: Rng) -> int:
        return bisect_right(self.cumulative, rng.below(self.total))


@dataclass(frozen=True)
class Profile:
    """How much to generate. `PHASE6` is the documented target; tests use smaller profiles."""

    patients: int = 1000
    providers: int = 50
    appointments: int = 5000
    hl7_messages: int = 10000
    audit_events: int = 15000
    history_days: int = 365
    future_days: int = 28
    hl7_registered_per_mille: int = 300  # of patients, registered through an ADT^A04 message
    hl7_replay_per_mille: int = 50  # of messages: A04 for an MRN that already exists
    patient_updates_per_mille: int = 1500  # REST patient.update events per 1000 patients
    reschedule_per_mille: int = 80  # of non-cancelled appointments
    past_cancel_per_mille: int = 130
    future_cancel_per_mille: int = 120

    def problems(self) -> list[str]:
        found = []
        if self.patients < 10 or self.providers < 1 or self.appointments < 1:
            found.append("at least 10 patients, 1 provider and 1 appointment are needed")
        if self.history_days < 30 or self.future_days < 7:
            found.append("history_days must be at least 30 and future_days at least 7")
        if self.providers > 200:
            found.append("at most 200 providers (phone numbers are drawn from 555-0100..0199)")
        return found


PHASE6 = Profile()


class PatientRow(NamedTuple):
    first_name: str
    last_name: str
    date_of_birth: date
    gender: str
    mrn: str
    registered_at: datetime
    source: str  # "api" or "hl7"


class ProviderRow(NamedTuple):
    first_name: str
    last_name: str
    specialty: str
    email: str | None
    phone: str | None
    created_at: datetime


class AppointmentRow(NamedTuple):
    patient: int  # index into Dataset.patients
    provider: int  # index into Dataset.providers
    starts_at: datetime
    ends_at: datetime
    status: str
    reason: str | None
    created_at: datetime


class Hl7Row(NamedTuple):
    sending_application: str
    sending_facility: str
    message_control_id: str
    message_type: str
    status: str
    received_at: datetime


class AuditRow(NamedTuple):
    user_id: int
    action: str
    resource_type: str
    resource_index: int  # index into patients, providers or appointments
    outcome: str
    details: dict
    created_at: datetime


@dataclass
class Dataset:
    anchor: datetime
    seed: int
    profile: Profile
    patients: list[PatientRow] = field(default_factory=list)
    providers: list[ProviderRow] = field(default_factory=list)
    appointments: list[AppointmentRow] = field(default_factory=list)
    hl7_messages: list[Hl7Row] = field(default_factory=list)
    audit_events: list[AuditRow] = field(default_factory=list)

    def summary(self) -> dict:
        statuses: dict[str, int] = {}
        for row in self.appointments:
            statuses[row.status] = statuses.get(row.status, 0) + 1
        actions: dict[str, int] = {}
        for event in self.audit_events:
            actions[event.action] = actions.get(event.action, 0) + 1
        return {
            "dataset": DATASET_ID,
            "seed": self.seed,
            "anchor": self.anchor.isoformat(),
            "patients": len(self.patients),
            "patient_identifiers": len(self.patients),
            "providers": len(self.providers),
            "specialties": len({p.specialty for p in self.providers}),
            "appointments": len(self.appointments),
            "appointment_statuses": dict(sorted(statuses.items())),
            "hl7_messages": len(self.hl7_messages),
            "audit_events": len(self.audit_events),
            "audit_actions": dict(sorted(actions.items())),
            "first_event": min(
                (e.created_at for e in self.audit_events), default=self.anchor
            ).isoformat(),
        }

    def digest(self) -> str:
        """SHA-256 over every generated row in a fixed text form: equal digests mean equal data."""
        sha = hashlib.sha256()
        for name in ("patients", "providers", "appointments", "hl7_messages", "audit_events"):
            sha.update(name.encode())
            for row in getattr(self, name):
                sha.update(repr(tuple(row)).encode())
        return sha.hexdigest()


def _midnight(moment: datetime) -> datetime:
    utc = moment.astimezone(UTC)
    return datetime(utc.year, utc.month, utc.day, tzinfo=UTC)


def _is_holiday_lull(day: datetime) -> bool:
    return (day.month == 12 and day.day >= 20) or (day.month == 1 and day.day <= 2)


def _day_weights(profile: Profile, day0: datetime, first: int, last: int, *, weekends: int):
    """Weight of each day offset in [first, last): weekdays busy, Fridays lighter, weekends at
    `weekends` per 100, a gentle rise over the year, a lull around the new year, and a taper
    for dates ahead of the anchor."""
    span = profile.history_days + profile.future_days
    weights = []
    for offset in range(first, last):
        day = day0 + timedelta(days=offset)
        weekday = day.weekday()
        weight = weekends if weekday >= 5 else (80 if weekday == 4 else 100)
        weight = weight * (100 + (offset + profile.history_days) * 30 // span)
        if _is_holiday_lull(day):
            weight //= 2
        if offset >= 0:
            weight = weight * max(15, 100 - 3 * offset) // 100
        weights.append(weight)
    return Weighted(weights)


def _allocate(total: int, shares: list[int]) -> list[int]:
    """Largest-remainder split of `total` by `shares`, giving every share at least one."""
    count = len(shares)
    if total < count:
        return [1 if i < total else 0 for i in range(count)]
    base = [max(1, total * share // sum(shares)) for share in shares]
    while sum(base) > total:
        base[base.index(max(base))] -= 1
    order = sorted(range(count), key=lambda i: (-(total * shares[i] % sum(shares)), i))
    index = 0
    while sum(base) < total:
        base[order[index % count]] += 1
        index += 1
    return base


def _make_providers(profile: Profile, rng: Rng, first_day: datetime) -> list[ProviderRow]:
    used = min(len(SPECIALTIES), profile.providers)
    counts = _allocate(profile.providers, [s[1] for s in SPECIALTIES[:used]])
    seen: set[str] = set()
    rows = []
    for spec_index in range(used):
        for _ in range(counts[spec_index]):
            first, last = rng.pick(FIRST_NAMES), rng.pick(LAST_NAMES)
            local = f"{first}.{last}".lower()
            suffix = 1
            email = f"{local}@example.org"
            while email in seen:
                suffix += 1
                email = f"{local}{suffix}@example.org"
            seen.add(email)
            has_phone = not rng.chance(150)
            phone = f"555-01{rng.below(100):02d}" if has_phone else None
            rows.append(
                ProviderRow(
                    first,
                    last,
                    SPECIALTIES[spec_index][0],
                    None if rng.chance(100) else email,
                    phone,
                    first_day + timedelta(hours=8, minutes=rng.below(120)),
                )
            )
    return rows


def _date_of_birth(rng: Rng, anchor_day: datetime) -> date:
    low, high, _ = AGE_BANDS[Weighted([b[2] for b in AGE_BANDS]).draw(rng)]
    age = rng.between(low, high)
    return anchor_day.date() - timedelta(days=age * 365 + rng.below(365))


def _make_patients(profile: Profile, rng: Rng, day0: datetime) -> list[PatientRow]:
    history = profile.history_days
    early = Weighted([1] * min(30, history))
    later = _day_weights(profile, day0, -history, 0, weekends=0)
    gender = Weighted([g[1] for g in GENDERS])
    drafts = []
    for number in range(profile.patients):
        if number == 0:
            offset = -history
        elif rng.chance(350):
            offset = -history + early.draw(rng)
        else:
            offset = -history + later.draw(rng)
        moment = (
            day0
            + timedelta(days=offset)
            + timedelta(hours=BUSINESS_START_HOUR + rng.below(8), minutes=rng.below(60))
        )
        drafts.append(
            (
                moment,
                rng.pick(FIRST_NAMES),
                rng.pick(LAST_NAMES),
                _date_of_birth(rng, day0),
                GENDERS[gender.draw(rng)][0],
            )
        )
    drafts.sort(key=lambda d: d[0])
    chosen = list(range(profile.patients))
    rng.shuffle(chosen)
    registered_by_hl7 = set(chosen[: profile.patients * profile.hl7_registered_per_mille // 1000])
    return [
        PatientRow(
            first,
            last,
            born,
            gender_name,
            f"{MRN_PREFIX}{index + 1:06d}",
            moment,
            "hl7" if index in registered_by_hl7 else "api",
        )
        for index, (moment, first, last, born, gender_name) in enumerate(drafts)
    ]


def _eligible(rule: str, patient: PatientRow, on: datetime) -> bool:
    born = patient.date_of_birth
    age = on.year - born.year - ((on.month, on.day) < (born.month, born.day))
    if rule == "minors":
        return age < 18
    if rule == "adults":
        return age >= 18
    if rule == "women":
        return age >= 18 and patient.gender == "female"
    return True


def _make_appointments(profile, rng, day0, anchor, patients, providers) -> list[AppointmentRow]:
    history, future = profile.history_days, profile.future_days
    days = _day_weights(profile, day0, -history + 1, future, weekends=0)
    day_offset = -history + 1
    rules = {s[0]: (s[2], s[3], s[4]) for s in SPECIALTIES}
    shares = {s[0]: s[1] for s in SPECIALTIES}
    provider_weight = Weighted([shares[p.specialty] * (50 + rng.below(101)) for p in providers])
    # Patients are in registration order, so everyone registered before a day is a prefix.
    registered_days = [(p.registered_at - day0).days for p in patients]
    patient_weights = []
    running = 0
    for _ in patients:
        pick = rng.below(100)
        running += 1 if pick < 60 else (3 if pick < 90 else 8)
        patient_weights.append(running)
    last_provider: dict[int, int] = {}
    provider_slots: dict[int, set[tuple[int, int]]] = {}
    patient_times: set[tuple[int, datetime]] = set()
    cap = anchor - timedelta(minutes=1)
    rows: list[AppointmentRow] = []
    for _ in range(profile.appointments):
        for _attempt in range(2000):
            offset = day_offset + days.draw(rng)
            prefix = bisect_right(registered_days, offset - 1)
            if prefix == 0:
                continue
            patient = bisect_right(patient_weights, rng.below(patient_weights[prefix - 1]))
            if patient in last_provider and rng.chance(550):
                provider = last_provider[patient]
            else:
                provider = provider_weight.draw(rng)
            minutes, rule, _ = rules[providers[provider].specialty]
            if not _eligible(rule, patients[patient], day0 + timedelta(days=offset)):
                continue
            slots = BUSINESS_MINUTES // minutes
            slot = rng.below(slots)
            taken = provider_slots.setdefault(provider, set())
            if (offset, slot) in taken:
                free = [s for s in range(slots) if (offset, s) not in taken]
                if not free:
                    continue
                slot = rng.pick(free)
            starts_at = (
                day0
                + timedelta(days=offset, hours=BUSINESS_START_HOUR)
                + timedelta(minutes=slot * minutes)
            )
            if (patient, starts_at) in patient_times:
                continue
            taken.add((offset, slot))
            patient_times.add((patient, starts_at))
            last_provider[patient] = provider
            break
        else:
            raise ValueError("could not place every appointment; the profile is too dense")
        past = starts_at < anchor
        cancelled = rng.chance(
            profile.past_cancel_per_mille if past else profile.future_cancel_per_mille
        )
        status = "cancelled" if cancelled else ("completed" if past else "scheduled")
        lead = timedelta(hours=rng.between(2, 21 * 24))
        created_at = max(starts_at - lead, patients[patient].registered_at + timedelta(minutes=10))
        created_at = min(created_at, cap, starts_at - timedelta(minutes=30))
        reason = None if rng.chance(100) else rng.pick(rules[providers[provider].specialty][2])
        rows.append(
            AppointmentRow(
                patient,
                provider,
                starts_at,
                starts_at + timedelta(minutes=minutes),
                status,
                reason,
                created_at,
            )
        )
    rows.sort(key=lambda r: (r.starts_at, r.provider))
    return rows


def _business_moment(rng: Rng, day: datetime) -> datetime:
    return day + timedelta(
        hours=BUSINESS_START_HOUR + rng.below(9), minutes=rng.below(60), seconds=rng.below(60)
    )


def _any_hour_moment(rng: Rng, day: datetime) -> datetime:
    hour = rng.between(6, 21) if rng.chance(900) else rng.below(24)
    return day + timedelta(hours=hour, minutes=rng.below(60), seconds=rng.below(60))


def build_dataset(
    profile: Profile,
    seed: int,
    anchor: datetime,
    actors: dict[str, list[int]],
) -> Dataset:
    """
    Generates everything for `profile`. `actors` maps a role ("admin", "clinician", "scheduler")
    to the ids of existing users to attribute audit events to; "admin" is required.
    """
    problems = profile.problems()
    if problems:
        raise ValueError("; ".join(problems))
    if anchor.utcoffset() is None:
        raise ValueError("the anchor must include a UTC offset")
    if not actors.get("admin"):
        raise ValueError("at least one admin user id is needed to attribute audit events")

    rng = Rng(seed)
    day0 = _midnight(anchor)
    cap = anchor - timedelta(minutes=1)
    data = Dataset(anchor=anchor, seed=seed, profile=profile)
    data.providers = _make_providers(profile, rng, day0 - timedelta(days=profile.history_days))
    data.patients = _make_patients(profile, rng, day0)
    data.appointments = _make_appointments(
        profile, rng, day0, anchor, data.patients, data.providers
    )

    def actor(*roles: str) -> int:
        pool = [uid for role in roles for uid in actors.get(role, [])] or actors["admin"]
        return rng.pick(pool)

    marker = {"synthetic_dataset": DATASET_ID}
    events: list[AuditRow] = []

    def event(action, kind, index, moment, source=None, message_type=None, roles=("admin",)):
        details = dict(marker)
        if source:
            details["source"] = source
        if message_type:
            details["message_type"] = message_type
        events.append(AuditRow(actor(*roles), action, kind, index, "success", details, moment))

    hl7: list[Hl7Row] = []
    sequence = 0

    def message(kind: str, moment: datetime) -> None:
        nonlocal sequence
        sequence += 1
        hl7.append(
            Hl7Row(
                rng.pick(HL7_APPLICATIONS),
                rng.pick(HL7_FACILITIES),
                f"SYN{sequence:07d}",
                kind,
                "processed",
                moment,
            )
        )

    for index, provider in enumerate(data.providers):
        event("provider.create", "provider", index, provider.created_at)
    for index, patient in enumerate(data.patients):
        if patient.source == "hl7":
            message("ADT^A04", patient.registered_at - timedelta(seconds=2))
            event(
                "patient.create",
                "patient",
                index,
                patient.registered_at,
                source="hl7",
                message_type="ADT^A04",
            )
        else:
            event(
                "patient.create",
                "patient",
                index,
                patient.registered_at,
                source="api",
                roles=("admin", "clinician"),
            )
    for index, row in enumerate(data.appointments):
        event(
            "appointment.create", "appointment", index, row.created_at, roles=("admin", "scheduler")
        )
        if row.status == "cancelled":
            later = row.created_at + timedelta(minutes=rng.between(30, 21 * 24 * 60))
            event(
                "appointment.cancel",
                "appointment",
                index,
                min(later, row.starts_at - timedelta(minutes=5), cap),
                roles=("admin", "scheduler"),
            )
        elif rng.chance(profile.reschedule_per_mille):
            later = row.created_at + timedelta(minutes=rng.between(30, 14 * 24 * 60))
            event(
                "appointment.update",
                "appointment",
                index,
                min(later, row.starts_at - timedelta(minutes=5), cap),
                roles=("admin", "scheduler"),
            )

    history = profile.history_days
    patient_days = _day_weights(profile, day0, -history, 0, weekends=30)

    def update_target(pool: list[int] | None = None) -> tuple[int, datetime]:
        """A patient and a day after that patient's registration, so the update can follow it."""
        for _ in range(500):
            index = rng.pick(pool) if pool else rng.below(len(data.patients))
            registered = (data.patients[index].registered_at - day0).days
            offset = -history + patient_days.draw(rng)
            if offset > registered:
                return index, day0 + timedelta(days=offset)
        raise ValueError("could not find a day after a patient's registration for an update")

    for _ in range(profile.patients * profile.patient_updates_per_mille // 1000):
        index, day = update_target()
        event(
            "patient.update",
            "patient",
            index,
            min(_business_moment(rng, day), cap),
            source="api",
            roles=("admin", "clinician"),
        )

    replays = profile.hl7_messages * profile.hl7_replay_per_mille // 1000
    hl7_patients = [i for i, p in enumerate(data.patients) if p.source == "hl7"]
    for _ in range(replays if hl7_patients else 0):
        _, day = update_target(hl7_patients)
        message("ADT^A04", min(_any_hour_moment(rng, day), cap))

    # Every remaining message is an ADT^A08. Enough of them change the patient to bring the
    # audit trail to the requested size; the rest match what is already stored (no audit event).
    remaining_messages = profile.hl7_messages - len(hl7)
    needed_updates = profile.audit_events - len(events)
    if remaining_messages < 0 or needed_updates < 0 or needed_updates > remaining_messages:
        raise ValueError(
            "the profile is not consistent: "
            f"{len(events)} audit events exist before HL7 updates, {len(hl7)} messages exist, "
            f"{remaining_messages} A08 messages remain for {needed_updates} required updates"
        )
    changing = [True] * needed_updates + [False] * (remaining_messages - needed_updates)
    rng.shuffle(changing)
    for does_change in changing:
        index, day = update_target()
        moment = min(_any_hour_moment(rng, day), cap)
        message("ADT^A08", moment)
        if does_change:
            event("patient.update", "patient", index, moment, source="hl7", message_type="ADT^A08")

    events.sort(key=lambda e: e.created_at)
    hl7.sort(key=lambda m: (m.received_at, m.message_control_id))
    data.audit_events = events
    data.hl7_messages = hl7
    return data

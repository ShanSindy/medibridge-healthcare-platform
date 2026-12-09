"""
synthetic_dataset.py: the generator alone (no database).

Counts, determinism, referential and temporal integrity, what the backend's tables allow, the
backend's own audit and HL7 vocabulary, and the links between HL7 messages and audit events.
"""

from datetime import UTC, datetime, timedelta, timezone
from itertools import pairwise

import pytest

import synthetic_dataset as sd

ANCHOR = datetime(2031, 1, 6, tzinfo=UTC)
ACTORS = {"admin": [1, 2], "clinician": [3], "scheduler": [4, 5]}
SMALL = sd.Profile(
    patients=60,
    providers=8,
    appointments=200,
    hl7_messages=400,
    audit_events=500,
    history_days=90,
    future_days=14,
)
AUDITED_ACTIONS = {
    "patient.create",
    "patient.update",
    "provider.create",
    "appointment.create",
    "appointment.update",
    "appointment.cancel",
}


@pytest.fixture(scope="module")
def full():
    return sd.build_dataset(sd.PHASE6, sd.DEFAULT_SEED, ANCHOR, ACTORS)


@pytest.fixture(scope="module")
def small():
    return sd.build_dataset(SMALL, 7, ANCHOR, ACTORS)


# --- the generator's own building blocks ------------------------------------------------


def test_the_random_generator_matches_the_published_splitmix64_sequence():
    # The first outputs of SplitMix64 for seed 0 (Vigna's reference implementation). If this
    # fails, every dataset changes, on every platform.
    rng = sd.Rng(0)
    assert [rng.next() for _ in range(3)] == [
        0xE220A8397B1DCDAF,
        0x6E789E6AA1B965F4,
        0x06C45D188009454F,
    ]


def test_weighted_draws_never_pick_a_zero_weight_and_follow_the_weights():
    weighted = sd.Weighted([0, 5, 0, 15, 0])
    rng = sd.Rng(3)
    draws = [weighted.draw(rng) for _ in range(4000)]
    assert set(draws) == {1, 3}
    assert 0.2 < draws.count(1) / len(draws) < 0.3


def test_rng_helpers_stay_in_range_and_shuffle_keeps_every_item():
    rng = sd.Rng(11)
    assert {rng.between(3, 5) for _ in range(200)} == {3, 4, 5}
    assert {rng.pick("abc") for _ in range(100)} == {"a", "b", "c"}
    items = list(range(20))
    rng.shuffle(items)
    assert sorted(items) == list(range(20))
    assert items != list(range(20))
    assert not any(rng.chance(0) for _ in range(100))
    assert all(rng.chance(1000) for _ in range(100))


@pytest.mark.parametrize(
    ("total", "shares"), [(50, [12, 10, 9, 7]), (7, [1, 1, 1]), (3, [5, 1, 1, 1])]
)
def test_allocation_adds_up_and_gives_each_share_something_when_possible(total, shares):
    counts = sd._allocate(total, shares)
    assert sum(counts) == total
    if total >= len(shares):
        assert min(counts) >= 1


# --- volumes and determinism -------------------------------------------------------------


def test_the_phase6_profile_hits_every_target_exactly(full):
    summary = full.summary()
    assert (
        summary["patients"],
        summary["providers"],
        summary["appointments"],
        summary["hl7_messages"],
        summary["audit_events"],
    ) == (1000, 50, 5000, 10000, 15000)
    assert summary["specialties"] == 15
    assert set(summary["appointment_statuses"]) == {"cancelled", "completed", "scheduled"}
    assert set(summary["audit_actions"]) == AUDITED_ACTIONS


def test_the_same_inputs_give_identical_data_and_other_inputs_do_not():
    first = sd.build_dataset(SMALL, 7, ANCHOR, ACTORS)
    assert first.digest() == sd.build_dataset(SMALL, 7, ANCHOR, ACTORS).digest()
    assert first.digest() != sd.build_dataset(SMALL, 8, ANCHOR, ACTORS).digest()
    assert first.digest() != sd.build_dataset(SMALL, 7, ANCHOR + timedelta(days=1), ACTORS).digest()
    assert first.digest() != sd.build_dataset(SMALL, 7, ANCHOR, {"admin": [9]}).digest()


def test_the_generator_has_not_drifted():
    """A pinned digest: a change to the generator (or a platform difference) must be deliberate.
    When the data is meant to change, regenerate this value and say so in the pull request."""
    data = sd.build_dataset(SMALL, 7, ANCHOR, ACTORS)
    assert data.digest() == ("8a46ccb6da0c98d4c5248c8c2ca3adc52eb697293333930323753845976f06b5")


def test_a_non_midnight_anchor_with_an_offset_is_supported():
    anchor = datetime(2031, 1, 6, 15, 30, tzinfo=timezone(timedelta(hours=-6)))
    data = sd.build_dataset(SMALL, 7, anchor, ACTORS)
    assert max(e.created_at for e in data.audit_events) < anchor


# --- what the backend's tables and rules allow -------------------------------------------


def test_patients_providers_and_identifiers_are_valid_and_clearly_fictional(full):
    mrns = [p.mrn for p in full.patients]
    assert len(set(mrns)) == len(mrns) == 1000
    assert all(m.startswith(sd.MRN_PREFIX) for m in mrns)
    assert {p.gender for p in full.patients} <= {"male", "female", "other", "unknown"}
    assert all(p.date_of_birth < ANCHOR.date() for p in full.patients)
    assert full.patients == sorted(full.patients, key=lambda p: p.registered_at)
    emails = [p.email for p in full.providers if p.email]
    assert len(set(emails)) == len(emails)
    assert all(e.endswith("@example.org") for e in emails)
    assert all(p.phone is None or p.phone.startswith("555-01") for p in full.providers)
    assert all(p.first_name.strip() and p.last_name.strip() for p in full.patients + full.providers)
    assert all(
        row.created_at < min(p.registered_at for p in full.patients) for row in full.providers
    )


def test_ages_cover_children_adults_and_the_elderly(full):
    ages = [(ANCHOR.date() - p.date_of_birth).days // 365 for p in full.patients]
    assert min(ages) <= 5
    assert max(ages) >= 85
    assert 100 < sum(a < 18 for a in ages) < 220
    assert 150 < sum(a >= 65 for a in ages) < 330


def test_appointments_follow_the_tables_constraints(full):
    for row in full.appointments:
        assert row.ends_at > row.starts_at
        assert row.status in {"scheduled", "completed", "cancelled"}
        assert row.reason is None or len(row.reason) <= 500
        assert row.starts_at.weekday() < 5
        assert 13 <= row.starts_at.hour < 21
        assert row.starts_at.utcoffset() == timedelta(0)
        assert 0 <= row.patient < 1000
        assert 0 <= row.provider < 50
    live = [
        (a.provider, a.starts_at, a.ends_at) for a in full.appointments if a.status != "cancelled"
    ]
    by_provider: dict[int, list] = {}
    for provider, start, end in live:
        by_provider.setdefault(provider, []).append((start, end))
    for slots in by_provider.values():
        slots.sort()
        assert all(a[1] <= b[0] for a, b in pairwise(slots))


def test_past_appointments_are_never_still_scheduled_and_future_ones_never_completed(full):
    for row in full.appointments:
        if row.starts_at < ANCHOR:
            assert row.status in {"completed", "cancelled"}
        else:
            assert row.status in {"scheduled", "cancelled"}
    cancelled = sum(a.status == "cancelled" for a in full.appointments)
    assert 450 < cancelled < 900
    assert sum(a.starts_at >= ANCHOR for a in full.appointments) > 50


def test_an_appointment_follows_the_patients_registration_and_a_patient_is_never_double_booked(
    full,
):
    seen = set()
    for row in full.appointments:
        patient = full.patients[row.patient]
        assert patient.registered_at + timedelta(minutes=10) <= row.created_at < row.starts_at
        assert row.created_at <= ANCHOR - timedelta(minutes=1)
        key = (row.patient, row.starts_at)
        assert key not in seen
        seen.add(key)


def test_specialties_see_only_the_patients_they_would(full):
    rules = {s[0]: s[3] for s in sd.SPECIALTIES}
    for row in full.appointments:
        patient = full.patients[row.patient]
        born = patient.date_of_birth
        on = row.starts_at
        age = on.year - born.year - ((on.month, on.day) < (born.month, born.day))
        rule = rules[full.providers[row.provider].specialty]
        if rule == "minors":
            assert age < 18
        elif rule == "adults":
            assert age >= 18
        elif rule == "women":
            assert age >= 18
            assert patient.gender == "female"


def test_patients_return_to_the_same_provider_often_enough_to_show_continuity(full):
    visits: dict[int, list[int]] = {}
    for row in full.appointments:
        visits.setdefault(row.patient, []).append(row.provider)
    repeat_patients = [v for v in visits.values() if len(v) >= 3]
    assert len(repeat_patients) > 50
    assert sum(len(set(v)) < len(v) for v in repeat_patients) > len(repeat_patients) // 2


def test_twelve_months_of_activity_with_a_visible_trend(full):
    months = {}
    for row in full.appointments:
        months[(row.starts_at.year, row.starts_at.month)] = (
            months.get((row.starts_at.year, row.starts_at.month), 0) + 1
        )
    assert len(months) >= 12
    assert min(row.starts_at for row in full.appointments) < ANCHOR - timedelta(days=300)
    assert max(row.starts_at for row in full.appointments) < ANCHOR + timedelta(days=28)
    first_half = sum(a.starts_at < ANCHOR - timedelta(days=182) for a in full.appointments)
    past = sum(a.starts_at < ANCHOR for a in full.appointments)
    assert first_half < past - first_half  # busier in the second half of the year


# --- HL7 and audit: only what the backend records, and consistent ------------------------


def test_every_hl7_message_is_processed_unique_and_an_adt_a04_or_a08(full):
    assert {m.status for m in full.hl7_messages} == {"processed"}
    assert {m.message_type for m in full.hl7_messages} == {"ADT^A04", "ADT^A08"}
    keys = {
        (m.sending_application, m.sending_facility, m.message_control_id) for m in full.hl7_messages
    }
    assert len(keys) == len(full.hl7_messages) == 10000
    assert {m.sending_application for m in full.hl7_messages} <= set(sd.HL7_APPLICATIONS)
    assert {m.sending_facility for m in full.hl7_messages} <= set(sd.HL7_FACILITIES)
    times = [m.received_at for m in full.hl7_messages]
    assert times == sorted(times)
    assert times[-1] < ANCHOR


def test_audit_events_use_only_what_the_backend_audits_and_refer_to_real_records(full):
    sizes = {"patient": 1000, "provider": 50, "appointment": 5000}
    for event in full.audit_events:
        assert event.action in AUDITED_ACTIONS
        assert event.outcome == "success"
        assert event.action.split(".")[0] == event.resource_type
        assert 0 <= event.resource_index < sizes[event.resource_type]
        assert event.details["synthetic_dataset"] == sd.DATASET_ID
        assert event.created_at <= ANCHOR - timedelta(minutes=1)
    times = [e.created_at for e in full.audit_events]
    assert times == sorted(times)


def test_every_record_is_created_once_and_changed_only_afterwards(full):
    created: dict[tuple[str, int], datetime] = {}
    for event in full.audit_events:
        key = (event.resource_type, event.resource_index)
        if event.action.endswith(".create"):
            assert key not in created
            created[key] = event.created_at
    assert len(created) == 1000 + 50 + 5000
    for event in full.audit_events:
        if not event.action.endswith(".create"):
            assert event.created_at >= created[(event.resource_type, event.resource_index)]
    cancelled = {e.resource_index for e in full.audit_events if e.action == "appointment.cancel"}
    assert cancelled == {i for i, a in enumerate(full.appointments) if a.status == "cancelled"}
    assert len([e for e in full.audit_events if e.action == "appointment.cancel"]) == len(cancelled)


def test_hl7_messages_and_audit_events_describe_the_same_activity(full):
    hl7_patients = {i for i, p in enumerate(full.patients) if p.source == "hl7"}
    assert len(hl7_patients) == 300
    a04 = [m for m in full.hl7_messages if m.message_type == "ADT^A04"]
    assert len(a04) >= len(hl7_patients)
    sourced = [e for e in full.audit_events if e.details.get("source") == "hl7"]
    assert {e.details["message_type"] for e in sourced} == {"ADT^A04", "ADT^A08"}
    for kind in ("ADT^A04", "ADT^A08"):
        messages = sorted(m.received_at for m in full.hl7_messages if m.message_type == kind)
        events = sorted(e.created_at for e in sourced if e.details["message_type"] == kind)
        assert len(events) <= len(messages)
        # Each event has a tracked message of its type within two seconds, used once.
        remaining = list(messages)
        for moment in events:
            match = next(m for m in remaining if abs((m - moment).total_seconds()) <= 2)
            remaining.remove(match)
    created = [e for e in sourced if e.action == "patient.create"]
    assert {e.resource_index for e in created} == hl7_patients
    changing = [e for e in sourced if e.action == "patient.update"]
    assert 5000 < len(changing) < 9000
    assert all(e.created_at > full.patients[e.resource_index].registered_at for e in changing)


def test_audit_events_are_attributed_to_suitable_existing_users(full):
    allowed = {
        "provider.create": set(ACTORS["admin"]),
        "appointment": set(ACTORS["admin"] + ACTORS["scheduler"]),
        "patient": set(ACTORS["admin"] + ACTORS["clinician"]),
    }
    for event in full.audit_events:
        if event.details.get("source") == "hl7":
            assert event.user_id in ACTORS["admin"]
        elif event.action == "provider.create":
            assert event.user_id in allowed["provider.create"]
        else:
            assert event.user_id in allowed[event.resource_type]
    assert {e.user_id for e in full.audit_events} >= {1, 3, 4}


def test_without_clinicians_or_schedulers_an_administrator_takes_their_events():
    data = sd.build_dataset(SMALL, 7, ANCHOR, {"admin": [42]})
    assert {e.user_id for e in data.audit_events} == {42}


# --- refusals -----------------------------------------------------------------------------


def test_an_administrator_is_required():
    for actors in ({}, {"admin": []}, {"scheduler": [1]}):
        with pytest.raises(ValueError, match="admin"):
            sd.build_dataset(SMALL, 7, ANCHOR, actors)


def test_a_naive_anchor_is_refused():
    with pytest.raises(ValueError, match="UTC offset"):
        sd.build_dataset(SMALL, 7, datetime(2031, 1, 6), ACTORS)


@pytest.mark.parametrize(
    "profile",
    [
        sd.Profile(patients=5),
        sd.Profile(history_days=10),
        sd.Profile(providers=500),
        sd.Profile(appointments=0),
    ],
    ids=["few-patients", "short-history", "too-many-providers", "no-appointments"],
)
def test_unusable_profiles_are_refused(profile):
    assert profile.problems()
    with pytest.raises(ValueError, match=r"at (least|most)"):
        sd.build_dataset(profile, 1, ANCHOR, ACTORS)


def test_an_inconsistent_profile_is_refused_instead_of_producing_the_wrong_size():
    too_many_events = sd.Profile(
        patients=60, providers=8, appointments=200, hl7_messages=400, audit_events=3000
    )
    with pytest.raises(ValueError, match="not consistent"):
        sd.build_dataset(too_many_events, 1, ANCHOR, ACTORS)
    too_few_events = sd.Profile(
        patients=60, providers=8, appointments=200, hl7_messages=400, audit_events=100
    )
    with pytest.raises(ValueError, match="not consistent"):
        sd.build_dataset(too_few_events, 1, ANCHOR, ACTORS)


def test_a_profile_with_no_room_for_appointments_is_refused():
    crowded = sd.Profile(
        patients=10,
        providers=1,
        appointments=3000,
        hl7_messages=400,
        audit_events=5000,
        history_days=30,
        future_days=7,
    )
    with pytest.raises(ValueError, match="too dense"):
        sd.build_dataset(crowded, 1, ANCHOR, ACTORS)

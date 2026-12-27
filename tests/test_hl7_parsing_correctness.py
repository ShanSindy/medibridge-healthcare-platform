"""
HL7 v2 field handling for the ADT A04/A08 subset: delimiters, repetition, escaping, null and
absent values, bounds, and the acknowledgment of rejected and temporarily failed messages.
Synthetic data only.
"""

import psycopg
import pytest
from fastapi.testclient import TestClient

import main
import routers.hl7
from auth_dependencies import get_current_user
from hl7_parser import (
    HL7RejectionError,
    extract_hl7_message_metadata,
    parse_hl7_message,
    process_hl7_adt_message,
)
from tests.pg_helpers import verified_connection

PID = "PID|1||SYN-100^^^SYN_FAC^MR||Synthetic^Avery||19840315|F"


def adt(pid=PID, message_type="ADT^A04", control_id="SYN-P-1", encoding="^~\\&"):
    return (
        f"MSH|{encoding}|SYN_APP|SYN_FAC|MEDIBRIDGE|MEDIBRIDGE|20311201120000||{message_type}|"
        f"{control_id}|P|2.5\r{pid}"
    )


def pid(identifiers="SYN-100^^^SYN_FAC^MR", name="Synthetic^Avery", dob="19840315", sex="F"):
    return f"PID|1||{identifiers}||{name}||{dob}|{sex}"


# --- message type and delimiters -------------------------------------------------------------


@pytest.mark.parametrize(
    ("sent", "stored"),
    [("ADT^A04^ADT_A01", "ADT^A04"), ("ADT^A08^ADT_A01", "ADT^A08"), ("ADT^A04", "ADT^A04")],
)
def test_the_standard_message_structure_component_is_accepted(sent, stored):
    segments = parse_hl7_message(adt(message_type=sent))

    assert extract_hl7_message_metadata(segments)["message_type"] == stored


@pytest.mark.parametrize(
    "message",
    [
        adt(message_type="ADT^A01"),
        adt(message_type="ADT^A04^ADT_A05"),
        adt(encoding="$~\\&"),
    ],
)
def test_an_unsupported_header_is_rejected_with_the_segments_for_an_acknowledgment(message):
    with pytest.raises(HL7RejectionError) as rejected:
        parse_hl7_message(message)

    assert rejected.value.segments["MSH"][0][9] == "SYN-P-1"


def test_only_cr_and_lf_end_a_segment():
    patient = process_hl7_adt_message(adt(pid(name="Synthetic^Av\u2028ery")))

    assert patient["first_name"] == "Av\u2028ery"


# --- repetition, components and escaping -----------------------------------------------------


def test_the_first_name_repetition_and_the_surname_subcomponent_are_used():
    patient = process_hl7_adt_message(adt(pid(name="van Synthetic&van^Avery~Alias^Sam")))

    assert (patient["last_name"], patient["first_name"]) == ("van Synthetic", "Avery")


@pytest.mark.parametrize(
    "identifiers",
    [
        "SYN-100^^^SYN_FAC^MR~SYN-OTHER^^^X^PI",
        "SYN-OTHER^^^X^PI~SYN-100^^^SYN_FAC^MR",
        "SYN-100^^^SYN_FAC^MR~SYN-100^^^OTHER^MR",
    ],
)
def test_the_medical_record_number_is_chosen_by_identifier_type(identifiers):
    assert process_hl7_adt_message(adt(pid(identifiers=identifiers)))["mrn"] == "SYN-100"


@pytest.mark.parametrize(
    "identifiers",
    ["SYN-1~SYN-2", "SYN-1^^^A^MR~SYN-2^^^B^MR", "SYN-1^^^A^PI~SYN-2^^^B^SS"],
)
def test_ambiguous_identifiers_are_rejected(identifiers):
    with pytest.raises(ValueError, match="exactly one medical record number"):
        process_hl7_adt_message(adt(pid(identifiers=identifiers)))


def test_delimiter_escape_sequences_are_decoded():
    patient = process_hl7_adt_message(
        adt(pid(identifiers="A\\F\\B^^^X^MR", name="O\\T\\Brien^Jo\\S\\Ann\\R\\x\\E\\y"))
    )

    assert patient["mrn"] == "A|B"
    assert patient["last_name"] == "O&Brien"
    assert patient["first_name"] == "Jo^Ann~x\\y"


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("Synthetic^Av\\X0D\\ery", "unsupported HL7 escape"),
        ("Synthetic^Av\\.br\\ery", "unsupported HL7 escape"),
        ("Synthetic^Avery\\", "unterminated HL7 escape"),
        ("Synthetic^Av&ery", "subcomponents"),
        ("Synthetic^Av\x00ery", "control characters"),
        ("Synthetic^" + "a" * 101, "at most 100"),
        ('Synthetic^""', "first and last name"),
        ('""^Avery', "first and last name"),
    ],
)
def test_values_that_would_be_altered_or_cannot_be_stored_are_rejected(name, message):
    with pytest.raises(ValueError, match=message):
        process_hl7_adt_message(adt(pid(name=name)))


def test_values_at_the_column_width_are_accepted():
    patient = process_hl7_adt_message(
        adt(pid(identifiers="M" * 100, name="L" * 100 + "^" + "F" * 100))
    )

    assert len(patient["mrn"]) == len(patient["first_name"]) == len(patient["last_name"]) == 100


def test_a_future_date_of_birth_is_rejected():
    with pytest.raises(ValueError, match="future"):
        process_hl7_adt_message(adt(pid(dob="29840315")))


@pytest.mark.parametrize(
    ("sex", "gender"),
    [("", None), ('""', "unknown"), ("U", "unknown"), ("A", "unknown"), ("f^Female", "female")],
)
def test_an_absent_gender_differs_from_an_unknown_one(sex, gender):
    assert process_hl7_adt_message(adt(pid(sex=sex)))["gender"] == gender


@pytest.mark.parametrize(
    "control_id", ["C" * 200, "SYN\x00"], ids=["too-long", "control-character"]
)
def test_an_unusable_control_id_is_rejected(control_id):
    with pytest.raises(ValueError, match="too long or malformed"):
        extract_hl7_message_metadata(parse_hl7_message(adt(control_id=control_id)))


def test_an_unrecognized_gender_code_is_rejected():
    with pytest.raises(ValueError, match="administrative sex"):
        process_hl7_adt_message(adt(pid(sex="X")))


def test_trailing_fields_may_be_omitted():
    truncated = "PID|1||SYN-100^^^SYN_FAC^MR||Synthetic^Avery||19840315"

    assert process_hl7_adt_message(adt(truncated))["gender"] is None


def test_a_trailing_empty_subcomponent_is_ignored():
    assert process_hl7_adt_message(adt(pid(name="Synthetic^Avery&")))["first_name"] == "Avery"


@pytest.mark.parametrize("identifiers", ["123^^^USA^SS", "123^^^USA^SS~", "1^^^X^DL"])
def test_a_lone_identifier_of_another_type_is_not_used_as_the_mrn(identifiers):
    with pytest.raises(ValueError, match="does not contain a medical record number"):
        process_hl7_adt_message(adt(pid(identifiers=identifiers)))


@pytest.mark.parametrize("identifiers", ["123", "123^^^SYN_FAC", "123^^^SYN_FAC^PI"])
def test_a_lone_untyped_or_internal_identifier_is_used(identifiers):
    assert process_hl7_adt_message(adt(pid(identifiers=identifiers)))["mrn"] == "123"


# --- through the endpoint --------------------------------------------------------------------


@pytest.fixture
def client(disposable_database):
    with verified_connection(disposable_database) as conn:
        user_id = conn.execute(
            "INSERT INTO users (username, email, password_hash, role) "
            "VALUES ('synthetic.parsing', 'parsing@example.org', 'unused', 'admin') RETURNING id"
        ).fetchone()[0]
    previous = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[get_current_user] = lambda: {"id": user_id, "role": "admin"}
    try:
        yield TestClient(main.app, raise_server_exceptions=False)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


def post(client, message, ack=True):
    accept = "application/hl7-v2" if ack else "application/json"
    return client.post(
        "/hl7/adt", content=message, headers={"Content-Type": "text/plain", "Accept": accept}
    )


def stored(disposable_database):
    with verified_connection(disposable_database) as conn:
        patients = conn.execute("SELECT last_name, gender FROM patients").fetchall()
        messages = conn.execute("SELECT COUNT(*) FROM hl7_messages").fetchone()[0]
    return patients, messages


def test_an_unsupported_message_type_is_answered_with_ar(client, disposable_database):
    response = post(client, adt(message_type="ORU^R01"))

    assert response.status_code == 400
    assert "\rMSA|AR|SYN-P-1|Unsupported HL7 message type." in response.text
    assert stored(disposable_database) == ([], 0)


def test_an_update_without_gender_keeps_the_stored_gender(client, disposable_database):
    assert post(client, adt()).status_code == 200

    update = adt(pid(name="Changed^Avery", sex=""), "ADT^A08", "SYN-P-2")
    assert post(client, update).status_code == 200

    assert stored(disposable_database) == ([("Changed", "female")], 2)


def test_an_explicit_null_gender_clears_it(client, disposable_database):
    post(client, adt())

    post(client, adt(pid(sex='""'), "ADT^A08", "SYN-P-2"))

    assert stored(disposable_database) == ([("Synthetic", "unknown")], 2)


def test_a_registration_without_gender_is_stored_as_unknown(client, disposable_database):
    post(client, adt(pid(sex="")))

    assert stored(disposable_database) == ([("Synthetic", "unknown")], 1)


def test_a_body_that_is_not_utf8_is_rejected_and_stores_nothing(client, disposable_database):
    body = adt(pid(name="Synthetic^Ren\u00e9e")).encode("latin-1")

    response = post(client, body)

    assert response.status_code == 400
    assert response.json() == {"detail": "HL7 message must be valid UTF-8."}
    assert stored(disposable_database) == ([], 0)


def test_a_temporary_database_outage_asks_the_sender_to_retry(client, monkeypatch):
    def unreachable(*args, **kwargs):
        raise psycopg.OperationalError("synthetic: connection refused")

    monkeypatch.setattr(routers.hl7, "register_patient_from_hl7", unreachable)

    response = post(client, adt())

    assert response.status_code == 503
    assert response.headers["retry-after"] == "10"
    assert "\rMSA|AE|SYN-P-1|Service temporarily unavailable" in response.text

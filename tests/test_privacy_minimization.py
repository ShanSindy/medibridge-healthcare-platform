"""
Personal data is not echoed in rejection text (P5-M5).

A malformed HL7 line can carry patient data in its first field, so the segment-name rejection
is a fixed message. The HTTP response for a rejected message must not contain the input line.
Synthetic data only.
"""

import pytest
from fastapi.testclient import TestClient

import main
from auth_dependencies import get_current_user

SENTINEL = "SYNTHETIC^PATIENTNAME"


@pytest.fixture
def client():
    previous = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[get_current_user] = lambda: {
        "id": 1,
        "username": "synthetic.privacy",
        "email": "privacy@example.org",
        "role": "admin",
        "is_active": True,
    }
    try:
        yield TestClient(main.app, raise_server_exceptions=False)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


def test_invalid_segment_name_error_does_not_echo_the_line():
    from hl7_parser import parse_hl7_message

    message = (
        "MSH|^~\\&|HOSPITAL_APP|GENERAL_HOSPITAL|MediBridge|Integration|20261109110000||"
        "ADT^A04|MSG-PRIV-1|P|2.5\r"
        f"{SENTINEL}|1||MRN-PRIV-1||Doe^Jane||19900101|F\r"
    )

    with pytest.raises(ValueError, match=r"^Invalid HL7 segment name\.$") as raised:
        parse_hl7_message(message)

    assert SENTINEL not in str(raised.value)


def test_rejected_hl7_request_response_does_not_echo_the_line(client):
    message = (
        "MSH|^~\\&|HOSPITAL_APP|GENERAL_HOSPITAL|MediBridge|Integration|20261109110000||"
        "ADT^A04|MSG-PRIV-2|P|2.5\r"
        f"{SENTINEL}|1||MRN-PRIV-2||Doe^Jane||19900101|F\r"
    )

    response = client.post("/hl7/adt", content=message, headers={"Content-Type": "text/plain"})

    assert response.status_code == 400
    assert response.json() == {"detail": "Invalid HL7 segment name."}
    assert SENTINEL not in response.text

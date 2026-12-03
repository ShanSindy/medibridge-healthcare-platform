"""
REST patient and provider list search and pagination (the directory API).

Expected results are written out from the synthetic data below, never computed by the code
under test. The unfiltered list calls and the FHIR search routes are characterized here and
must not change. The search and pagination rules are documented in docs/api.md. Filters
and paging run as SQL on this session's disposable database.
"""

from datetime import date

import pytest
from fastapi.testclient import TestClient

import main
import patient_service
import provider_service
from auth_dependencies import get_current_user
from tests.pg_helpers import verified_connection

PATIENTS = {
    "joanna": ("Joanna", "Smith", date(1980, 1, 31), "female"),
    "john": ("john", "smithson", date(1975, 12, 1), "male"),
    "jo": ("Jo", "Smyth", date(2000, 2, 29), "other"),
    "percy": ("Percy", "100%_Synthetic", date(1999, 9, 9), "unknown"),
    "una": ("Una", "O_Neil", date(1988, 8, 8), "male"),
    "bea": ("Bea", "Path\\Name", date(1977, 7, 7), "female"),
    "noor": ("Noor", "Plain", date(1950, 5, 5), "male"),
}
# joanna carries SHARED-7 under one system only; john's pipe value is split at the first "|".
IDENTIFIERS = [
    ("joanna", "urn:a", "MRN-1"),
    ("joanna", "urn:b", "SHARED-7"),
    ("john", "urn:a", "MRN-2"),
    ("john", "urn:pipe", "a|b"),
]

PROVIDERS = [
    ("Jane", "Smith", "Cardiology"),
    ("jane", "Smythe", "cardiology"),
    ("Ana", "Sm_th", "Card%iology"),
    ("Bo", "O'Brien", "Neurology"),
    ("Lee", "Smith", "Oncology"),
]

PATIENT_FIELDS = {"id", "first_name", "last_name", "date_of_birth", "gender"}
PROVIDER_FIELDS = {"id", "first_name", "last_name", "specialty", "email", "phone", "created_at"}
TOTAL = "X-Total-Count"


def _user(role: str) -> dict:
    return {
        "id": None,
        "username": f"synthetic.{role}",
        "email": f"{role}@example.org",
        "role": role,
        "is_active": True,
    }


# --- fixtures ----------------------------------------------------------------------------


@pytest.fixture
def direct(disposable_database):
    with verified_connection(disposable_database) as conn:
        yield conn


@pytest.fixture
def client_for():
    previous = dict(main.app.dependency_overrides)

    def make(role: str) -> TestClient:
        main.app.dependency_overrides[get_current_user] = lambda: _user(role)
        return TestClient(main.app, raise_server_exceptions=False)

    try:
        yield make
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


@pytest.fixture
def client(client_for):
    return client_for("admin")


@pytest.fixture
def patients(direct) -> dict:
    """The synthetic patients in insertion order (so ids ascend in this order)."""
    ids = {}
    for key, (first, last, born, gender) in PATIENTS.items():
        ids[key] = direct.execute(
            "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
            "VALUES (%s, %s, %s, %s) RETURNING id",
            (first, last, born, gender),
        ).fetchone()[0]
    for key, system, value in IDENTIFIERS:
        direct.execute(
            "INSERT INTO patient_identifiers (patient_id, system, value) VALUES (%s, %s, %s)",
            (ids[key], system, value),
        )
    return ids


@pytest.fixture
def bulk(direct) -> list[int]:
    """Thirty patients sharing the family prefix 'Bulk', in id order, for paging."""
    return [
        direct.execute(
            "INSERT INTO patients (first_name, last_name, date_of_birth, gender) "
            "VALUES ('Pager', %s, %s, 'other') RETURNING id",
            (f"Bulk{n:02d}", date(1990, 1, 1)),
        ).fetchone()[0]
        for n in range(30)
    ]


@pytest.fixture
def providers(direct) -> list[int]:
    """The synthetic providers in insertion order (ids ascend in this order)."""
    return [
        direct.execute(
            "INSERT INTO providers (first_name, last_name, specialty) "
            "VALUES (%s, %s, %s) RETURNING id",
            (first, last, specialty),
        ).fetchone()[0]
        for first, last, specialty in PROVIDERS
    ]


def ids_of(response) -> list[int]:
    return [item["id"] for item in response.json()]


def patient_json(ids: dict, key: str) -> dict:
    first, last, born, gender = PATIENTS[key]
    return {
        "id": ids[key],
        "first_name": first,
        "last_name": last,
        "date_of_birth": born.isoformat(),
        "gender": gender,
    }


# --- patients: unfiltered calls are unchanged ---------------------------------------------


def test_unfiltered_patient_list_is_unchanged(client, patients):
    response = client.get("/patients")

    assert response.status_code == 200
    assert TOTAL not in response.headers
    assert response.json() == [patient_json(patients, key) for key in PATIENTS]


def test_unfiltered_patient_list_of_an_empty_table_is_empty(client):
    response = client.get("/patients")

    assert response.status_code == 200
    assert response.json() == []
    assert TOTAL not in response.headers


def test_patient_rows_expose_no_identifiers(client, patients):
    body = client.get("/patients", params={"family": "smith"}).json()

    assert all(set(item) == PATIENT_FIELDS for item in body)


# --- patients: individual and combined filters --------------------------------------------

PATIENT_FILTERS = [
    ({"family": "smith"}, ["joanna", "john"]),
    ({"family": "SMI"}, ["joanna", "john"]),
    ({"family": "smithson"}, ["john"]),
    ({"family": "mith"}, []),
    ({"given": "jo"}, ["joanna", "john", "jo"]),
    ({"given": "Jo", "family": "Smy"}, ["jo"]),
    ({"family": "smith", "given": "jo"}, ["joanna", "john"]),
    ({"family": "smith", "given": "joa"}, ["joanna"]),
    ({"identifier": "MRN-1"}, ["joanna"]),
    ({"identifier": "urn:a|MRN-2"}, ["john"]),
    ({"identifier": "urn:a|MRN-1"}, ["joanna"]),
    # Matches the same patient under one identifier only: returned once.
    ({"identifier": "SHARED-7"}, ["joanna"]),
    ({"identifier": "urn:b|SHARED-7"}, ["joanna"]),
    ({"identifier": "urn:a|SHARED-7"}, []),
    # The value after the first "|" is the identifier value.
    ({"identifier": "urn:pipe|a|b"}, ["john"]),
    ({"identifier": "a|b"}, []),
    ({"family": "smith", "identifier": "urn:a|MRN-2"}, ["john"]),
    ({"family": "smith", "given": "jo", "identifier": "urn:pipe|a|b"}, ["john"]),
    ({"family": "nobody"}, []),
    ({"family": ""}, list(PATIENTS)),  # an empty prefix value matches every record
    ({"given": ""}, list(PATIENTS)),
    ({"identifier": ""}, []),  # an empty identifier is an exact match: no empty values stored
    ({"identifier": "urn:a|"}, []),
    ({"identifier": "|"}, []),
]


@pytest.mark.parametrize("params, expected", PATIENT_FILTERS)
def test_patient_filters_individually_and_combined(client, patients, params, expected):
    response = client.get("/patients", params=params)

    assert response.status_code == 200
    assert ids_of(response) == [patients[key] for key in expected]
    assert response.headers[TOTAL] == str(len(expected))


# --- patients: literal wildcards and injection resistance ---------------------------------

WILDCARD_FAMILIES = [
    ("100%", ["percy"]),
    ("100%_", ["percy"]),
    ("100_", []),  # "_" is a literal character, not "any one character"
    ("O_N", ["una"]),
    ("OXN", []),
    ("%", []),
    ("_", []),
    ("%ith", []),  # prefix matching only, no infix matches
    ("Path\\", ["bea"]),
    ("Path\\\\", []),
]


@pytest.mark.parametrize("family, expected", WILDCARD_FAMILIES)
def test_wildcards_and_backslashes_match_literally(client, patients, family, expected):
    response = client.get("/patients", params={"family": family})

    assert response.status_code == 200
    assert ids_of(response) == [patients[key] for key in expected]


HOSTILE_PARAMS = [
    {"family": "' OR '1'='1"},
    {"given": "x' OR 1=1 --"},
    {"identifier": "x' OR '1'='1"},
    {"family": "smith'; DELETE FROM patients; --"},
    {"family": "\\"},
]


@pytest.mark.parametrize("params", HOSTILE_PARAMS)
def test_hostile_values_match_nothing_and_change_nothing(client, patients, params):
    response = client.get("/patients", params=params)

    assert response.status_code == 200
    assert response.json() == []
    assert response.headers[TOTAL] == "0"
    assert ids_of(client.get("/patients")) == [patients[key] for key in PATIENTS]


# --- patients: pagination -----------------------------------------------------------------


def test_limit_and_offset_pages_of_a_filtered_search(client, bulk):
    params = {"family": "Bulk"}

    first = client.get("/patients", params={**params, "limit": 10})
    last = client.get("/patients", params={**params, "limit": 10, "offset": 25})
    beyond = client.get("/patients", params={**params, "limit": 10, "offset": 30})

    assert ids_of(first) == bulk[:10]
    assert first.headers[TOTAL] == "30"
    assert ids_of(last) == bulk[25:30]
    assert last.headers[TOTAL] == "30"
    assert beyond.json() == []
    assert beyond.headers[TOTAL] == "30"


def test_offset_without_limit_uses_a_default_page_of_25(client, bulk):
    first = client.get("/patients", params={"family": "Bulk", "offset": 0})
    rest = client.get("/patients", params={"family": "Bulk", "offset": 25})

    assert ids_of(first) == bulk[:25]
    assert ids_of(rest) == bulk[25:30]
    assert first.headers[TOTAL] == rest.headers[TOTAL] == "30"


def test_filtering_without_pagination_returns_every_match(client, bulk):
    response = client.get("/patients", params={"family": "Bulk"})

    assert ids_of(response) == bulk
    assert response.headers[TOTAL] == "30"


def test_limit_boundaries_are_1_and_100(client, bulk):
    one = client.get("/patients", params={"family": "Bulk", "limit": 1})
    hundred = client.get("/patients", params={"family": "Bulk", "limit": 100})

    assert ids_of(one) == bulk[:1]
    assert ids_of(hundred) == bulk
    assert hundred.headers[TOTAL] == "30"


def test_largest_valid_offset_is_accepted(client, bulk):
    response = client.get("/patients", params={"family": "Bulk", "limit": 1, "offset": 2**63 - 1})

    assert response.status_code == 200
    assert response.json() == []
    assert response.headers[TOTAL] == "30"


def test_unfiltered_paged_list_reports_the_whole_table_total(client, bulk):
    response = client.get("/patients", params={"limit": 3})

    assert ids_of(response) == bulk[:3]
    assert response.headers[TOTAL] == "30"


def test_pages_cover_every_match_once_in_id_order(client, direct, bulk):
    # An update rewrites the first row, so storage order differs from id order.
    direct.execute("UPDATE patients SET gender = gender WHERE id = %s", (bulk[0],))

    collected = []
    for offset in range(0, 30, 7):
        page = client.get("/patients", params={"family": "Bulk", "limit": 7, "offset": offset})
        assert page.headers[TOTAL] == "30"
        collected += ids_of(page)

    assert collected == bulk


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"limit": -1},
        {"limit": "abc"},
        {"limit": 1.5},
        {"offset": -1},
        {"offset": "x"},
        {"offset": 2**63},
        {"family": "Bulk", "limit": 0},
        {"family": "Bulk", "limit": 10, "offset": 2**63},
    ],
)
def test_invalid_pagination_is_rejected(client, bulk, params):
    response = client.get("/patients", params=params)

    assert response.status_code == 422


def test_empty_search_reports_total_zero(client, patients):
    response = client.get("/patients", params={"family": "nobody", "limit": 5})

    assert response.status_code == 200
    assert response.json() == []
    assert response.headers[TOTAL] == "0"


# --- patients: roles ----------------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "clinician", "scheduler"])
def test_roles_with_patient_read_can_search(client_for, patients, role):
    response = client_for(role).get("/patients", params={"family": "smith"})

    assert response.status_code == 200
    assert response.headers[TOTAL] == "2"


def test_viewer_cannot_search_patients(client_for, patients):
    response = client_for("viewer").get("/patients", params={"family": "smith"})

    assert response.status_code == 403


def test_identifier_search_returns_no_identifiers_and_follows_roles(client_for, patients):
    """Matching on an identifier never adds identifiers or MRNs to the returned patients."""
    response = client_for("clinician").get(
        "/patients", params={"identifier": "urn:a|MRN-1", "limit": 5}
    )

    assert response.status_code == 200
    assert ids_of(response) == [patients["joanna"]]
    assert all(set(item) == PATIENT_FIELDS for item in response.json())
    assert "MRN-1" not in response.text
    assert client_for("viewer").get("/patients", params={"identifier": "MRN-1"}).status_code == 403


def test_unauthenticated_patient_search_is_rejected(patients):
    response = TestClient(main.app).get("/patients", params={"family": "smith"})

    assert response.status_code == 401


# --- patients: FHIR search is unchanged ---------------------------------------------------


def test_fhir_patient_search_is_unchanged(client, patients):
    response = client.get("/fhir/Patient", params={"family": "smith", "_count": 1})

    assert response.status_code == 200
    assert TOTAL not in response.headers
    body = response.json()
    assert body["total"] == 2
    assert len(body["entry"]) == 1


# --- providers: unfiltered calls are unchanged --------------------------------------------


def test_unfiltered_provider_list_is_unchanged(client, providers):
    response = client.get("/providers")

    assert response.status_code == 200
    assert TOTAL not in response.headers
    assert ids_of(response) == providers
    assert all(set(item) == PROVIDER_FIELDS for item in response.json())


# --- providers: name, specialty and combined filters --------------------------------------

PROVIDER_FILTERS = [
    # name is a prefix of the first name or of the last name.
    ({"name": "jane"}, [0, 1]),
    ({"name": "JAN"}, [0, 1]),
    ({"name": "smith"}, [0, 4]),
    ({"name": "smy"}, [1]),
    ({"name": "Ana"}, [2]),
    ({"name": "Lee"}, [4]),
    ({"name": "sm_"}, [2]),  # literal underscore
    ({"name": "sm%"}, []),  # literal percent
    ({"name": "Lee Smith"}, []),  # no full-name matching
    ({"name": "nobody"}, []),
    ({"specialty": "card"}, [0, 1, 2]),
    ({"specialty": "Card%"}, [2]),
    ({"specialty": "Card_"}, []),
    ({"specialty": "neuro"}, [3]),
    ({"specialty": "Card%iology"}, [2]),
    ({"name": "jane", "specialty": "card"}, [0, 1]),
    ({"name": "smith", "specialty": "onc"}, [4]),
    ({"name": "smith", "specialty": "card"}, [0]),
    ({"name": ""}, [0, 1, 2, 3, 4]),  # an empty prefix value matches every record
    ({"specialty": ""}, [0, 1, 2, 3, 4]),
]


@pytest.mark.parametrize("params, expected", PROVIDER_FILTERS)
def test_provider_filters_individually_and_combined(client, providers, params, expected):
    response = client.get("/providers", params=params)

    assert response.status_code == 200
    assert ids_of(response) == [providers[i] for i in expected]
    assert response.headers[TOTAL] == str(len(expected))


@pytest.mark.parametrize("name", ["' OR '1'='1", "x%' OR 1=1 --", "\\"])
def test_provider_hostile_values_match_nothing(client, providers, name):
    response = client.get("/providers", params={"name": name, "specialty": name})

    assert response.status_code == 200
    assert response.json() == []
    assert response.headers[TOTAL] == "0"
    assert ids_of(client.get("/providers")) == providers


def test_provider_pagination_and_totals(client, providers):
    page = client.get("/providers", params={"limit": 2})
    last = client.get("/providers", params={"limit": 2, "offset": 4})
    default_page = client.get("/providers", params={"offset": 1})
    filtered = client.get("/providers", params={"specialty": "card"})

    assert ids_of(page) == providers[:2]
    assert page.headers[TOTAL] == "5"
    assert ids_of(last) == providers[4:]
    assert last.headers[TOTAL] == "5"
    assert ids_of(default_page) == providers[1:]
    assert default_page.headers[TOTAL] == "5"
    assert ids_of(filtered) == providers[:3]
    assert filtered.headers[TOTAL] == "3"


def test_provider_empty_search_reports_total_zero(client, providers):
    response = client.get("/providers", params={"name": "nobody", "limit": 3})

    assert response.status_code == 200
    assert response.json() == []
    assert response.headers[TOTAL] == "0"


@pytest.mark.parametrize(
    "params",
    [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 2**63}, {"limit": "x"}],
)
def test_provider_invalid_pagination_is_rejected(client, providers, params):
    assert client.get("/providers", params=params).status_code == 422


@pytest.mark.parametrize("role", ["admin", "clinician", "scheduler", "viewer"])
def test_every_role_can_search_providers(client_for, providers, role):
    response = client_for(role).get("/providers", params={"name": "smith"})

    assert response.status_code == 200
    assert ids_of(response) == [providers[0], providers[4]]


def test_provider_search_is_unchanged_for_fhir_practitioners(client, providers):
    response = client.get("/fhir/Practitioner", params={"family": "smi", "_count": 1})

    assert response.status_code == 200
    assert TOTAL not in response.headers
    assert response.json()["total"] == 2


# --- services -----------------------------------------------------------------------------


def test_patient_search_without_count_returns_every_match(patients, bulk):
    rows, total = patient_service.search_patients(family="Bulk", count=None)

    assert [row["id"] for row in rows] == bulk
    assert total == 30


def test_provider_search_without_count_returns_every_match(providers):
    rows, total = provider_service.search_providers(count=None)

    assert [row["id"] for row in rows] == providers
    assert total == 5

"""
Non-FHIR request-validation responses (P5-M1C).

Each 422 entry carries only loc, msg and type. Messages come from a fixed map keyed by
Pydantic's error type; submitted values, custom validator text, dictionary keys and extra
field names are never returned. Probe routes exist only in these tests, on the real app,
and are removed afterwards. Sentinels are synthetic.
"""

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_core import PydanticCustomError

import main
from auth_dependencies import get_current_user

SENT_VALUE = "SYNTH-VALUE-8812"
SENT_KEY = "SYNTH-KEY-3341"
SENT_CUSTOM = "SYNTH-CUSTOM-5590"
SENT_EXTRA = "SYNTH-EXTRA-2207"
SENT_JSON = "SYNTH-JSON-4418"
SENT_ITEM = "SYNTH-ITEM-6629"

SAFE_KEYS = {"loc", "msg", "type"}


class Nested(BaseModel):
    code: int


class Probe(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    count: int
    nested: Nested

    @field_validator("name")
    @classmethod
    def reject_custom(cls, value: str) -> str:
        if value.startswith("custom"):
            raise ValueError(f"custom rule failed for {SENT_CUSTOM}")
        if value.startswith("typed"):
            raise PydanticCustomError("sentinel_rule", f"typed rule failed for {SENT_CUSTOM}")
        return value


class Many(BaseModel):
    """Twenty-five required integers, so that a bad payload produces more than 20 errors."""

    a01: int
    a02: int
    a03: int
    a04: int
    a05: int
    a06: int
    a07: int
    a08: int
    a09: int
    a10: int
    a11: int
    a12: int
    a13: int
    a14: int
    a15: int
    a16: int
    a17: int
    a18: int
    a19: int
    a20: int
    a21: int
    a22: int
    a23: int
    a24: int
    a25: int


@pytest.fixture
def probes():
    saved = list(main.app.router.routes)

    def model_route(payload: Probe):
        return {"ok": True}

    def dict_route(payload: dict[str, int]):
        return {"ok": True}

    def many_route(payload: Many):
        return {"ok": True}

    def query_route(item_id: int, limit: int):
        return {"ok": True}

    def multi_route(first: Nested, second: Nested):
        return {"ok": True}

    main.app.add_api_route("/__probe/model", model_route, methods=["POST"])
    main.app.add_api_route("/__probe/dict", dict_route, methods=["POST"])
    main.app.add_api_route("/__probe/many", many_route, methods=["POST"])
    main.app.add_api_route("/__probe/query/{item_id}", query_route, methods=["GET"])
    main.app.add_api_route("/__probe/multi", multi_route, methods=["POST"])
    try:
        yield
    finally:
        main.app.router.routes[:] = saved


@pytest.fixture
def client(probes):
    previous = dict(main.app.dependency_overrides)
    main.app.dependency_overrides[get_current_user] = lambda: {
        "id": 1,
        "username": "validation_test_admin",
        "email": "validation-admin@example.org",
        "role": "admin",
        "is_active": True,
    }
    try:
        yield TestClient(main.app, raise_server_exceptions=False)
    finally:
        main.app.dependency_overrides.clear()
        main.app.dependency_overrides.update(previous)


def _assert_only_safe_keys(detail):
    assert isinstance(detail, list)
    for entry in detail:
        assert set(entry) == SAFE_KEYS


def _detail(response):
    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"detail"}
    _assert_only_safe_keys(body["detail"])
    return body["detail"]


def test_path_and_query_names_declared_by_the_route_are_kept(client):
    path_detail = _detail(client.get(f"/__probe/query/{SENT_ITEM}?limit=1"))
    assert path_detail == [
        {
            "loc": ["path", "item_id"],
            "msg": "Input should be a valid integer",
            "type": "int_parsing",
        }
    ]
    query_detail = _detail(client.get("/__probe/query/1?limit=SYNTH-QUERY-1"))
    assert query_detail == [
        {"loc": ["query", "limit"], "msg": "Input should be a valid integer", "type": "int_parsing"}
    ]


def test_top_level_model_fields_are_trusted(client):
    response = client.post(
        "/__probe/model",
        json={"name": "ok", "count": SENT_VALUE, "nested": {"code": 1}},
    )
    detail = _detail(response)
    assert detail == [
        {"loc": ["body", "count"], "msg": "Input should be a valid integer", "type": "int_parsing"}
    ]
    assert SENT_VALUE not in response.text


def test_nested_model_fields_are_not_trusted_beyond_the_first_level(client):
    response = client.post(
        "/__probe/model",
        json={"name": "ok", "count": 1, "nested": {"code": SENT_VALUE}},
    )
    detail = _detail(response)
    assert detail[0]["loc"] == ["body", "nested", "?"]
    assert SENT_VALUE not in response.text


def test_dictionary_keys_are_untrusted_even_when_they_equal_schema_names(client):
    # The dict body has no declared first-level names, so its key is client-controlled.
    response = client.post("/__probe/dict", json={"name": SENT_KEY})
    detail = _detail(response)
    assert detail[0]["loc"] == ["body", "?"]
    assert "name" not in json.dumps(detail)
    assert SENT_KEY not in response.text


def test_extra_field_names_are_never_returned(client):
    response = client.post(
        "/__probe/model",
        json={"name": "ok", "count": 1, "nested": {"code": 1}, SENT_EXTRA: 1},
    )
    detail = _detail(response)
    assert detail == [
        {"loc": ["body", "?"], "msg": "Extra field is not allowed", "type": "extra_forbidden"}
    ]
    assert SENT_EXTRA not in response.text


def test_custom_validator_messages_are_replaced_by_the_fixed_fallback(client):
    response = client.post(
        "/__probe/model",
        json={"name": "custom value", "count": 1, "nested": {"code": 1}},
    )
    detail = _detail(response)
    assert detail == [{"loc": ["body", "name"], "msg": "Invalid value", "type": "value_error"}]
    assert SENT_CUSTOM not in response.text


def test_unknown_error_categories_use_the_generic_fallback(client):
    response = client.post(
        "/__probe/model",
        json={"name": "typed value", "count": 1, "nested": {"code": 1}},
    )
    detail = _detail(response)
    assert detail == [{"loc": ["body", "name"], "msg": "Invalid value", "type": "value_error"}]
    assert "sentinel_rule" not in response.text
    assert SENT_CUSTOM not in response.text


def test_malformed_json_is_a_fixed_message(client):
    response = client.post(
        "/__probe/model",
        content=f'{{"name": "{SENT_JSON}", '.encode(),
        headers={"Content-Type": "application/json"},
    )
    detail = _detail(response)
    assert detail[0]["type"] == "json_invalid"
    assert detail[0]["msg"] == "Malformed JSON"
    assert SENT_JSON not in response.text


def test_errors_are_bounded_to_twenty(client):
    payload = {f"a{i:02d}": SENT_VALUE for i in range(1, 26)}
    response = client.post("/__probe/many", json=payload)
    detail = _detail(response)
    assert len(detail) == 20
    assert SENT_VALUE not in response.text


def test_location_depth_is_bounded_to_three_components():
    assert main._safe_location(("body", "a", "b", "c", "d"), {"body": {"a"}}, "int_parsing") == [
        "body",
        "a",
        "?",
    ]


def test_multiple_body_parameters_trust_the_parameter_name_only(client):
    response = client.post(
        "/__probe/multi",
        json={"first": {"code": SENT_VALUE}, "second": {"code": 1}},
    )
    detail = _detail(response)
    assert detail[0]["loc"] == ["body", "first", "?"]
    assert SENT_VALUE not in response.text


def test_production_route_missing_field_keeps_the_trusted_name(client):
    response = client.post("/patients", json={"last_name": SENT_VALUE})
    detail = _detail(response)
    locations = [entry["loc"] for entry in detail]
    assert ["body", "first_name"] in locations
    assert all(set(entry) == SAFE_KEYS for entry in detail)
    assert SENT_VALUE not in response.text


def test_fhir_validation_remains_an_operation_outcome(client):
    response = client.get("/fhir/Patient/abc")
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/fhir+json"
    assert response.json()["resourceType"] == "OperationOutcome"


def test_validation_access_event_is_sanitized(client):
    import logging

    lines: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record):
            lines.append(record.getMessage())

    handler = Collect()
    main.ACCESS_LOGGER.addHandler(handler)
    try:
        response = client.post(
            "/__probe/model",
            json={"name": "ok", "count": SENT_VALUE, "nested": {"code": 1}},
        )
    finally:
        main.ACCESS_LOGGER.removeHandler(handler)
    assert response.status_code == 422
    text = "\n".join(lines)
    assert "route=/__probe/model status=422 outcome=completed response_complete=yes" in text
    assert SENT_VALUE not in text


def _validation_error_properties(app):
    schema = app.openapi()["components"]["schemas"]["ValidationError"]
    return set(schema["properties"]), set(schema["required"])


def test_openapi_describes_the_safe_entry_on_first_generation():
    assert _validation_error_properties(main.app) == (SAFE_KEYS, SAFE_KEYS)


def test_openapi_stays_narrowed_on_repeated_calls():
    main.app.openapi()
    assert _validation_error_properties(main.app) == (SAFE_KEYS, SAFE_KEYS)
    assert _validation_error_properties(main.app) == (SAFE_KEYS, SAFE_KEYS)


def test_openapi_stays_narrowed_after_explicit_cache_invalidation():
    main.app.openapi()
    saved = main.app.openapi_schema
    main.app.openapi_schema = None
    try:
        assert _validation_error_properties(main.app) == (SAFE_KEYS, SAFE_KEYS)
    finally:
        main.app.openapi_schema = saved


def test_openapi_stays_narrowed_after_a_route_change_regenerates_the_schema(probes):
    # Reproduces the failure sequence: a schema is generated and narrowed, the routes then
    # change, and FastAPI regenerates the schema, discarding the earlier edit.
    assert _validation_error_properties(main.app) == (SAFE_KEYS, SAFE_KEYS)

    def regenerate():
        return {}

    main.app.add_api_route("/__probe/regenerate", regenerate, methods=["GET"])
    assert _validation_error_properties(main.app) == (SAFE_KEYS, SAFE_KEYS)


def test_separate_application_instances_are_narrowed_independently():
    other = main.SafeFastAPI()

    def route(item_id: int):
        return {}

    other.add_api_route("/other/{item_id}", route, methods=["GET"])
    assert _validation_error_properties(other) == (SAFE_KEYS, SAFE_KEYS)
    assert _validation_error_properties(main.app) == (SAFE_KEYS, SAFE_KEYS)


def test_unrelated_schemas_and_operations_are_preserved():
    schema = main.app.openapi()
    schemas = schema["components"]["schemas"]
    assert "HTTPValidationError" in schemas
    assert schemas["HTTPValidationError"]["properties"]["detail"]["items"] == {
        "$ref": "#/components/schemas/ValidationError"
    }
    assert "PatientCreate" in schemas
    assert "422" in schema["paths"]["/patients"]["post"]["responses"]


def test_documented_entry_agrees_with_the_actual_response(client):
    response = client.post("/patients", json={"last_name": "Lee"})
    properties, required = _validation_error_properties(main.app)
    assert response.status_code == 422
    for entry in response.json()["detail"]:
        assert set(entry) == properties
        assert set(entry) >= required

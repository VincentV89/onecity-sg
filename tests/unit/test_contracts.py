"""Contract alignment: Pydantic mirrors vs contracts/openapi.yaml and contracts/event.schema.json."""

import json

import jsonschema
import pytest
from conftest import ROOT
from onecity_contracts.models import (
    CompareRequest,
    EffectiveConfig,
    EventType,
    PerformanceRequest,
    RunRequest,
    RunStatus,
)
from pydantic import ValidationError

OPENAPI = json.loads((ROOT / "contracts" / "openapi.yaml").read_text())
EVENT_SCHEMA = json.loads((ROOT / "contracts" / "event.schema.json").read_text())


def test_openapi_is_json_and_has_12_paths():
    assert len(OPENAPI["paths"]) >= 12


@pytest.mark.parametrize(
    "model,name",
    [
        (RunRequest, "RunRequest"),
        (CompareRequest, "CompareRequest"),
        (PerformanceRequest, "PerformanceRequest"),
    ],
)
def test_request_models_match_openapi_fields(model, name):
    schema = OPENAPI["components"]["schemas"][name]
    assert set(model.model_fields) == set(schema["properties"])
    required = {k for k, f in model.model_fields.items() if f.is_required()}
    assert required == set(schema.get("required", []))


def test_effective_config_has_all_openapi_required_fields():
    required = set(OPENAPI["components"]["schemas"]["EffectiveConfig"]["required"])
    assert required <= set(EffectiveConfig.model_fields)


def test_run_status_and_event_enums_match_contracts():
    assert {s.value for s in RunStatus} == set(
        OPENAPI["components"]["schemas"]["Run"]["properties"]["status"]["enum"]
    )
    assert {e.value for e in EventType} == set(EVENT_SCHEMA["properties"]["type"]["enum"])


@pytest.mark.parametrize("bad", [None, "true", 1, 0, "false"])
@pytest.mark.parametrize("field", ["context_enabled", "duckdb_enabled"])
def test_run_request_rejects_non_boolean_flags(field, bad):
    body = {"question": "q", "release_id": "r", "context_enabled": True, "duckdb_enabled": False}
    body[field] = bad
    with pytest.raises(ValidationError):
        RunRequest.model_validate(body)


def test_run_request_rejects_missing_flag_and_unknown_field():
    with pytest.raises(ValidationError):
        RunRequest.model_validate({"question": "q", "release_id": "r", "context_enabled": True})
    with pytest.raises(ValidationError):
        RunRequest.model_validate(
            {
                "question": "q",
                "release_id": "r",
                "context_enabled": True,
                "duckdb_enabled": True,
                "engine": "DuckDB",
            }
        )


def test_question_length_cap():
    ok = {"question": "x" * 2000, "release_id": "r", "context_enabled": True, "duckdb_enabled": True}
    RunRequest.model_validate(ok)
    with pytest.raises(ValidationError):
        RunRequest.model_validate({**ok, "question": "x" * 2001})


def test_event_schema_accepts_well_formed_event():
    ev = {
        "run_id": "r",
        "sequence": 1,
        "timestamp": "2026-12-09T00:00:00Z",
        "type": "accepted",
        "payload": {},
    }
    jsonschema.validate(ev, EVENT_SCHEMA)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({**ev, "sequence": 0}, EVENT_SCHEMA)


def test_public_questions_file_is_current_and_has_no_gold_fields():
    from onecity_eval.public_questions import OUT, build

    assert json.loads(OUT.read_text()) == build()
    text = OUT.read_text()
    for forbidden in ("reference_sql", "required_assertions", "required_tables", "expected_status"):
        assert forbidden not in text

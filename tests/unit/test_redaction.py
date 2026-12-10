"""No secrets or presigned links in traces/logs (T13 offline part)."""

import json
import logging

from onecity_core.logging_setup import JsonFormatter
from onecity_core.redaction import find_leaks, redact, redact_text

# Generate deterministic, synthetic access key IDs to exercise both prefix patterns.
TEMPORARY_ACCESS_ID = "ASIA" + "0" * 16
LONG_TERM_ACCESS_ID = "AKIA" + "0" * 16
PRESIGNED = (
    "https://s3.ap-southeast-1.amazonaws.com/blobs.data.gov.sg/d_1.geojson?X-Amz-Algorithm=AWS4-HMAC-SHA256"
    f"&X-Amz-Credential={TEMPORARY_ACCESS_ID}%2F20261209&X-Amz-Signature=abcdef0123456789"
)


def test_presigned_query_removed_path_kept():
    out = redact_text(f"downloaded {PRESIGNED} ok")
    assert "X-Amz-Signature" not in out and "blobs.data.gov.sg/d_1.geojson" in out
    assert find_leaks(out) == []


def test_keys_and_tokens_redacted_in_nested_payloads():
    header_value = "sample-account-value"
    payload = {
        "headers": {"AccountKey": header_value, "Authorization": "Bearer xyz"},
        "note": f"AccountKey: Zm9vYmFyYmF6MTIz and {LONG_TERM_ACCESS_ID}",
        "list": [PRESIGNED],
    }
    out = json.dumps(redact(payload))
    assert find_leaks(out) == [] and header_value not in out and LONG_TERM_ACCESS_ID not in out


def test_json_log_formatter_redacts():
    rec = logging.makeLogRecord({"msg": f"fetch {PRESIGNED}", "levelname": "INFO", "name": "t"})
    rec.run_id = "r1"
    line = JsonFormatter().format(rec)
    assert find_leaks(line) == [] and json.loads(line)["run_id"] == "r1"

"""No secrets or presigned links in traces/logs (T13 offline part)."""

import json
import logging

from onecity_core.logging_setup import JsonFormatter
from onecity_core.redaction import find_leaks, redact, redact_text

PRESIGNED = (
    "https://s3.ap-southeast-1.amazonaws.com/blobs.data.gov.sg/d_1.geojson?X-Amz-Algorithm=AWS4-HMAC-SHA256"
    "&X-Amz-Credential=ASIAU7LWPY2WA6GXTV4C%2F20261209&X-Amz-Signature=abcdef0123456789"
)


def test_presigned_query_removed_path_kept():
    out = redact_text(f"downloaded {PRESIGNED} ok")
    assert "X-Amz-Signature" not in out and "blobs.data.gov.sg/d_1.geojson" in out
    assert find_leaks(out) == []


def test_keys_and_tokens_redacted_in_nested_payloads():
    payload = {
        "headers": {"AccountKey": "abcd1234efgh", "Authorization": "Bearer xyz"},
        "note": "AccountKey: Zm9vYmFyYmF6MTIz and AKIAABCDEFGHIJKLMNOP",
        "list": [PRESIGNED],
    }
    out = json.dumps(redact(payload))
    assert find_leaks(out) == [] and "abcd1234efgh" not in out and "AKIAABCDEFGHIJKLMNOP" not in out


def test_json_log_formatter_redacts():
    rec = logging.makeLogRecord({"msg": f"fetch {PRESIGNED}", "levelname": "INFO", "name": "t"})
    rec.run_id = "r1"
    line = JsonFormatter().format(rec)
    assert find_leaks(line) == [] and json.loads(line)["run_id"] == "r1"

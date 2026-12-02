import json
import logging

from pivaan.logging_setup import JsonFormatter


def test_json_formatter_emits_structured_fields_only():
    record = logging.LogRecord("pivaan", logging.INFO, __file__, 1, "request", None, None)
    record.request_id = "abc"
    record.status = 200
    out = json.loads(JsonFormatter().format(record))
    assert out["msg"] == "request" and out["request_id"] == "abc" and out["status"] == 200
    assert "ts" in out and out["level"] == "INFO"

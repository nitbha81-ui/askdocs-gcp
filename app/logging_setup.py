"""
logging_setup.py - one JSON object per log line
===============================================
WHY JSON?
On Cloud Run, whatever the container writes to stdout/stderr is collected by Cloud Logging.
A plain-text line arrives as one opaque string. A line that is a JSON object arrives as
STRUCTURED data ("jsonPayload"), and Cloud Logging gives some keys special meaning:

    severity                        the log level (INFO, WARNING, ERROR...): filter and colour by it
    message                         the one-line summary shown in the Logs Explorer
    logging.googleapis.com/trace    "projects/P/traces/T": links the line to a Cloud Trace trace
    logging.googleapis.com/spanId   the span inside that trace

Every other key becomes a searchable field, e.g.  jsonPayload.metrics.ttft_ms > 2000
That is what makes the log-based metrics in scripts/setup_observability.sh possible:
Cloud Monitoring reads numbers straight out of these lines.

WHY NOT google-cloud-logging?
The client library sends logs over the network with extra dependencies and threads. Writing
JSON to stdout is the approach Cloud Run recommends: zero dependencies, no network calls in
the request path, and it works identically on a laptop, in Docker and on Hugging Face.
"""

import json
import logging
import sys
from datetime import datetime, timezone


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "severity": record.levelname,       # Cloud Logging maps this to the entry's severity
            "message": record.getMessage(),
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
        }
        # Extra structured fields: log.info("...", extra={"fields": {...}})
        entry.update(getattr(record, "fields", {}))
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        # default=str: datetimes and other objects become strings instead of crashing the logger
        return json.dumps(entry, default=str)


def setup_logging(level: str = "INFO") -> logging.Logger:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    log = logging.getLogger("askdocs")
    log.handlers[:] = [handler]              # idempotent: re-running doesn't duplicate lines
    log.setLevel(level)
    log.propagate = False                    # don't ALSO print through the root logger (double lines)
    return log

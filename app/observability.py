"""
observability.py - follow every request from the first byte to the last token
==============================================================================

WHAT THIS FILE DOES
-------------------
Each "work" request (ask, ask/stream, upload, delete, seed) gets one RequestTrace.
While the request runs, the code around it records:

  * SPANS   named stretches of time with a start and an end:
            embed_query, vector_search, llm.prefill, llm.decode, ...
  * EVENTS  single moments: first_byte, first_token, last_token, done
  * ATTRS   facts about the request: model names, token counts, scores, errors

When the request ends, finish() turns those into METRICS (definitions below), and
the trace is written to two places:

  1. stdout, as ONE JSON line. On Cloud Run that line lands in Cloud Logging for
     free (within the monthly allotment). It carries the Cloud Trace ID, so in the
     console you can jump from Cloud Run's own request trace to this line. Log-based
     metrics (scripts/setup_observability.sh) chart TTFT, TPOT and E2E from it.
  2. a TraceStore (memory or Firestore) that feeds the /dashboard page, which draws
     every request's lifecycle as a waterfall.

WHY BUILD IT OURSELVES INSTEAD OF A FULL TRACING STACK?
-------------------------------------------------------
For a classroom demo we want: zero extra services to run, no new dependencies, a
cost of roughly nothing, and code students can read in one sitting. Production teams
usually use OpenTelemetry and send spans to Cloud Trace; the concepts are identical
(trace, span, attributes, events), and the names below follow OpenTelemetry's style
so the jump is small. The README explains how you would swap this for OpenTelemetry.

THE METRICS, AND WHY EACH ONE MATTERS FOR AN LLM APP
---------------------------------------------------
All times are measured on the server with time.perf_counter() (a monotonic clock:
it never jumps when the system clock is adjusted), in milliseconds from the moment
our code starts handling the request.

  TTFB  time to first byte       request start -> first byte of the response body sent.
        With streaming we send a tiny "start" event immediately, so TTFB is small and
        the browser knows the request is alive. Without streaming, TTFB == E2E.

  TTFT  time to first token      request start -> first answer token sent to the user.
        (Non-streamed requests send every token at the end, so for them TTFT == E2E.)
        The number users FEEL: how long they stare at an empty box. It includes
        retrieval (embed + vector search) and the model's prefill (reading the prompt,
        and thinking, for models that think).

  model TTFT                     LLM call start -> first token. The model's share of TTFT.

  TPOT  time per output token    (last token time - first token time) / (output tokens - 1).
        How fast the text appears once it starts: the model's decode speed. 20 ms/token
        is about 50 tokens/s, faster than anyone reads.

  E2E   end-to-end latency       request start -> response finished.
        E2E ~= TTFT + TPOT x (output tokens - 1) + a little overhead.

  tokens/s                       output tokens / decode time. Throughput while streaming.

  retrieval                      embed_query + vector_search. RAG's own overhead.

  cold start                     True for the FIRST request an instance handles. On Cloud
        Run, a new instance must start the container and import Python libraries first;
        that delay happens BEFORE our code runs, so it doesn't show in our server-side
        TTFT. It shows in the CLIENT-side numbers, which is why we record both.

The browser also measures its own TTFB, TTFT and E2E (fetch start -> first chunk /
first token / done) and posts them back (POST /api/traces/{id}/client). The gap
between client and server numbers is network time plus anything before our code ran
(Cloud Run's front end, cold starts, queueing).

COST CONTROL
------------
* One JSON log line per request (~2-4 KB): far inside Cloud Logging's free allotment.
* Firestore store: one write per request, plus one more when the browser reports its
  numbers. The dashboard reads only traces NEWER than the newest one it already has
  (a cursor), so an idle dashboard refreshing every 5 s costs one read per refresh.
  A TTL policy deletes traces after TRACE_TTL_DAYS days.
* No Cloud Trace export, no OpenTelemetry collector, no extra service.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from app import config

# ----------------------------------------------------------------------------- instance identity
# Cloud Run can run several copies (instances) of the container. Knowing WHICH instance
# served a request explains outliers: "all the slow ones were on the instance that had just
# started". We make up a short random ID when the process starts; it lives as long as the
# instance does. (Cloud Run's metadata server can return the real instance ID, but that's an
# extra network call for no teaching benefit.)
INSTANCE_ID = uuid.uuid4().hex[:8]
INSTANCE_STARTED_AT = time.time()
REVISION = os.getenv("K_REVISION", "local")  # set by Cloud Run; "local" elsewhere
SERVICE = os.getenv("K_SERVICE", "askdocs")
_first_lock = threading.Lock()
_first_recorded = [False]  # becomes True after this instance records its first request


def _claim_cold_start() -> bool:
    """True exactly once per instance: for the first request it records. That request paid
    for (or followed right after) the container start, imports and client set-up."""
    with _first_lock:
        if _first_recorded[0]:
            return False
        _first_recorded[0] = True
        return True


def instance_info() -> dict:
    return {
        "instance_id": INSTANCE_ID,
        "revision": REVISION,
        "instance_uptime_s": round(time.time() - INSTANCE_STARTED_AT, 1),
        "platform": "cloud-run" if os.getenv("K_SERVICE") else "huggingface-spaces" if os.getenv("SPACE_ID") else "local",
    }


# ----------------------------------------------------------------------------- trace context
# Google's front end adds a trace header to every request it sends to Cloud Run, and Cloud
# Run records its own request span under that trace ID. If our log line carries the SAME
# trace ID in the special field "logging.googleapis.com/trace", the Logs Explorer and Trace
# Explorer show our line together with Cloud Run's request log. Free correlation.
#   X-Cloud-Trace-Context: TRACE_ID/SPAN_ID;o=1          (Google's older format)
#   traceparent: 00-TRACE_ID-SPAN_ID-01                  (W3C Trace Context, the standard)
_TRACEPARENT = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")


def parse_trace_header(headers) -> tuple[str | None, str | None]:
    tp = (headers.get("traceparent") or "").strip().lower()
    m = _TRACEPARENT.match(tp)
    if m:
        return m.group(1), m.group(2)
    xc = headers.get("x-cloud-trace-context") or ""
    if xc:
        trace_id, _, rest = xc.partition("/")
        span_id = rest.split(";")[0] if rest else None
        if re.fullmatch(r"[0-9a-fA-F]{32}", trace_id):
            return trace_id.lower(), span_id
    return None, None


# ----------------------------------------------------------------------------- the trace
class RequestTrace:
    """Everything we learn about one request. Cheap: a few lists and a dict."""

    def __init__(self, kind: str, route: str, headers=None, question: str | None = None):
        self.id = uuid.uuid4().hex[:16]          # our own ID, shown in the UI and the dashboard
        self.kind = kind                         # ask_stream | ask | ingest | delete | seed
        self.route = route
        self._t0 = time.perf_counter()           # monotonic start; every time below is relative to it
        self.started_at = datetime.now(timezone.utc)
        self.spans: list[dict] = []
        self.events: list[dict] = []
        self.attrs: dict = {}
        self.metrics: dict = {}
        self.token_times: list[float] = []       # ms of each streamed chunk: draws the "token rain"
        self.status = "running"
        self.error: str | None = None
        self.client: dict = {}                   # filled later by the browser's report
        self.cold_start = False                  # set by Recorder.record (first request on this instance)
        self.cloud_trace_id, self.cloud_span_id = parse_trace_header(headers or {})
        self._stack: list[str] = []              # names of open spans, to record nesting
        self._lock = threading.Lock()            # streaming runs in a worker thread
        if question is not None and config.TRACE_QUESTION_CHARS > 0:
            self.attrs["question"] = question[: config.TRACE_QUESTION_CHARS]

    # -- time ----------------------------------------------------------------
    def now_ms(self) -> float:
        return round((time.perf_counter() - self._t0) * 1000, 2)

    # -- spans: "how long did this step take, and what was inside it?" -------
    @contextmanager
    def span(self, name: str, **attrs):
        """with trace.span("vector_search", k=4): ...  records start, end and parent."""
        rec = {"name": name, "start_ms": self.now_ms(), "end_ms": None,
               "parent": self._stack[-1] if self._stack else None, "attrs": dict(attrs)}
        with self._lock:
            self.spans.append(rec)
        self._stack.append(name)
        try:
            yield rec["attrs"]                   # the caller can add attributes while inside
        except Exception as exc:
            rec["attrs"]["error"] = f"{type(exc).__name__}: {exc}"[:300]
            raise
        finally:
            self._stack.pop()
            rec["end_ms"] = self.now_ms()

    def add_span(self, name: str, start_ms: float, end_ms: float, parent: str | None = None, **attrs):
        """Record a span after the fact (used for prefill/decode, known only at the end)."""
        with self._lock:
            self.spans.append({"name": name, "start_ms": round(start_ms, 2), "end_ms": round(end_ms, 2),
                               "parent": parent, "attrs": attrs})

    # -- events: "when exactly did this happen?" -----------------------------
    def event(self, name: str, **attrs) -> float:
        t = self.now_ms()
        with self._lock:
            self.events.append({"name": name, "at_ms": t, **({"attrs": attrs} if attrs else {})})
        return t

    def event_time(self, name: str) -> float | None:
        return next((e["at_ms"] for e in self.events if e["name"] == name), None)

    def token(self) -> None:
        """Call once per streamed chunk. The first one is the TTFT moment."""
        t = self.now_ms()
        if not self.token_times:
            self.event("first_token")
        if len(self.token_times) < 2000:         # bound the size of the stored trace
            self.token_times.append(t)

    def set(self, **attrs) -> None:
        self.attrs.update({k: v for k, v in attrs.items() if v is not None})

    # -- finish: turn raw timings into the metrics people ask about ----------
    def finish(self, status: str = "ok", error: str | None = None) -> dict:
        if self.status != "running":             # finish() is idempotent: streaming has two exits
            return self.metrics
        self.status, self.error = status, (error[:500] if error else None)
        end = self.event("done")
        m: dict = {"e2e_ms": end}

        fb = self.event_time("first_byte")
        m["ttfb_ms"] = fb if fb is not None else end          # non-streaming: first byte = last byte

        ft = self.event_time("first_token")
        if ft is not None:
            # Streamed: the user sees the first token when we send it. Not streamed: the user
            # sees NOTHING until the whole response arrives, so their TTFT is the E2E time, even
            # though the model produced its first token much earlier (that stays in model_ttft_ms).
            m["ttft_ms"] = ft if fb is not None else end
            last = self.token_times[-1]
            out_tokens = self.attrs.get("output_tokens") or len(self.token_times)
            # TPOT needs at least two tokens: it's the gap BETWEEN tokens.
            if out_tokens and out_tokens > 1 and last > ft:
                m["tpot_ms"] = round((last - ft) / (out_tokens - 1), 2)
                m["tokens_per_s"] = round((out_tokens - 1) / ((last - ft) / 1000), 1)
            m["decode_ms"] = round(last - ft, 2)
            llm = next((s for s in self.spans if s["name"] == "llm"), None)
            if llm:
                m["model_ttft_ms"] = round(ft - llm["start_ms"], 2)

        m["retrieval_ms"] = round(sum((s["end_ms"] or end) - s["start_ms"] for s in self.spans
                                      if s["name"] in ("embed_query", "vector_search")), 2)
        m["cost_usd"] = self._cost()
        self.metrics = m
        return m

    def _cost(self) -> float:
        """Estimated model cost of this request. Zero when nothing ran on Vertex AI."""
        a = self.attrs
        usd = 0.0
        if a.get("llm_billable"):
            usd += (a.get("input_tokens") or 0) * config.PRICE_INPUT_PER_M / 1e6
            usd += ((a.get("output_tokens") or 0) + (a.get("thinking_tokens") or 0)) * config.PRICE_OUTPUT_PER_M / 1e6
        if a.get("embed_billable"):
            usd += (a.get("embed_tokens_est") or 0) * config.PRICE_EMBED_PER_M / 1e6
        return round(usd, 8)

    # -- output ----------------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "route": self.route, "status": self.status, "error": self.error,
            "started_at": self.started_at.isoformat(), "started_ts": self.started_at.timestamp(),
            "cold_start": self.cold_start, **instance_info(),
            "cloud_trace_id": self.cloud_trace_id,
            "metrics": self.metrics, "attrs": self.attrs,
            "spans": self.spans, "events": self.events, "token_times": self.token_times,
            "client": self.client,
        }

    def log(self, logger: logging.Logger) -> None:
        """One structured line per request. Cloud Logging indexes every key under jsonPayload.

        The trace fields tie this line to Cloud Run's own request entry in Cloud Trace.
        token_times is left out to keep the line small; the dashboard store keeps it.
        """
        d = self.to_dict()
        d.pop("token_times", None)
        fields = {"event": "request_trace", **d}
        project = config.GOOGLE_CLOUD_PROJECT
        if self.cloud_trace_id and project:
            fields["logging.googleapis.com/trace"] = f"projects/{project}/traces/{self.cloud_trace_id}"
            if self.cloud_span_id:
                fields["logging.googleapis.com/spanId"] = self.cloud_span_id
        m = self.metrics
        msg = (f"{self.kind} {self.status} e2e={m.get('e2e_ms')}ms ttft={m.get('ttft_ms', '-')}ms "
               f"tpot={m.get('tpot_ms', '-')}ms")
        (logger.warning if self.status not in ("ok", "not_found") else logger.info)(msg, extra={"fields": fields})


# ----------------------------------------------------------------------------- trace stores
class MemoryTraceStore:
    """Newest TRACE_KEEP traces of THIS instance, in a ring buffer. Free, but per instance."""

    name = "memory (this instance)"

    def __init__(self, keep: int):
        self._items: deque[dict] = deque(maxlen=keep)
        self._lock = threading.Lock()

    def save(self, trace: dict) -> None:
        with self._lock:
            self._items.append(trace)

    def list(self, since_ts: float = 0.0, limit: int = 100) -> list[dict]:
        with self._lock:
            items = [t for t in self._items if t["started_ts"] > since_ts]
        return sorted(items, key=lambda t: t["started_ts"], reverse=True)[:limit]

    def get(self, trace_id: str) -> dict | None:
        with self._lock:
            return next((t for t in self._items if t["id"] == trace_id), None)

    def add_client_metrics(self, trace_id: str, client: dict) -> bool:
        with self._lock:
            for t in self._items:
                if t["id"] == trace_id:
                    t["client"] = client
                    return True
        return False


class FirestoreTraceStore:
    """The "traces" collection: shared by every instance, deleted automatically by TTL.

    Cost per request: 1 write (save) + 1 write (browser's numbers). Reads happen only
    when someone opens the dashboard, and only for traces it hasn't seen (since_ts).
    """

    def __init__(self, project: str, database: str, ttl_days: int, client=None):
        if client is None:
            from google.cloud import firestore

            client = firestore.Client(project=project or None, database=database)
        self.db = client
        self.ttl_days = ttl_days
        self.name = f"Firestore traces (TTL {ttl_days} days)"

    def save(self, trace: dict) -> None:
        doc = dict(trace)
        # The TTL policy watches this field: Firestore deletes the document after this time.
        doc["expire_at"] = datetime.now(timezone.utc) + timedelta(days=self.ttl_days)
        self.db.collection("traces").document(trace["id"]).set(doc)

    def list(self, since_ts: float = 0.0, limit: int = 100) -> list[dict]:
        from google.cloud import firestore
        from google.cloud.firestore_v1.base_query import FieldFilter

        # A range filter and an order on the SAME field: Firestore's automatic single-field
        # index covers it, so no composite index is needed. Reads billed = documents returned
        # (minimum one per query), which is why the cursor keeps refreshes cheap.
        q = (self.db.collection("traces")
             .where(filter=FieldFilter("started_ts", ">", since_ts))
             .order_by("started_ts", direction=firestore.Query.DESCENDING)
             .limit(limit))
        return [_clean(d.to_dict()) for d in q.stream()]

    def get(self, trace_id: str) -> dict | None:
        snap = self.db.collection("traces").document(trace_id).get()
        return _clean(snap.to_dict()) if snap.exists else None

    def add_client_metrics(self, trace_id: str, client: dict) -> bool:
        ref = self.db.collection("traces").document(trace_id)
        try:
            ref.update({"client": client})   # update() fails if the document doesn't exist
            return True
        except Exception:
            return False


def _clean(d: dict | None) -> dict | None:
    if d is None:
        return None
    d.pop("expire_at", None)                 # a Firestore timestamp; the browser doesn't need it
    return d


def make_trace_store():
    if config.TRACE_STORE == "firestore":
        return FirestoreTraceStore(config.GOOGLE_CLOUD_PROJECT, config.FIRESTORE_DATABASE, config.TRACE_TTL_DAYS)
    if config.TRACE_STORE == "memory":
        return MemoryTraceStore(config.TRACE_KEEP)
    raise RuntimeError(f"Unknown TRACE_STORE={config.TRACE_STORE!r}. Use memory or firestore.")


class Recorder:
    """Finishes, logs and stores a trace. Storing must never break the user's request:
    if Firestore is down, we log the problem and the answer still goes out."""

    def __init__(self, store, logger: logging.Logger):
        self.store, self.log = store, logger

    def record(self, trace: RequestTrace, status: str = "ok", error: str | None = None) -> None:
        trace.cold_start = _claim_cold_start()
        trace.finish(status, error)
        trace.log(self.log)
        try:
            self.store.save(trace.to_dict())
        except Exception as exc:  # observability is best-effort by design
            self.log.error("trace store failed", extra={"fields": {"trace_id": trace.id, "error": str(exc)[:300]}})


# ----------------------------------------------------------------------------- helpers
def estimate_tokens(text: str) -> int:
    """Rough token count (about 4 characters per token in English). Used only where the API
    doesn't report tokens: embeddings cost estimate, offline mode."""
    return max(1, round(len(text) / 4))


def to_json_safe(obj):
    """Firestore returns datetimes; JSON responses need strings."""
    return json.loads(json.dumps(obj, default=str))

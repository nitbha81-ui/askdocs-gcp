"""
NEW: tests for streaming (Server-Sent Events) and request tracing.
They run offline, like the other API tests.
"""

import io
import json
import logging
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from app import config
from app.llm import GeminiWriter, LLMError
from app.main import app
from app.observability import FirestoreTraceStore, RequestTrace, parse_trace_header

TRACEPARENT = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOCAL_FILES_DIR", str(tmp_path))
    with TestClient(app) as c:
        yield c


def read_sse(client, question, headers=None):
    """POST to the stream endpoint and return [(event, data), ...] plus the response."""
    events = []
    with client.stream("POST", "/api/ask/stream", json={"question": question}, headers=headers or {}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        ev = None
        for line in r.iter_lines():
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                events.append((ev, json.loads(line[5:].strip())))
        return events, r


# ----------------------------------------------------------------------------- streaming
def test_stream_sends_start_sources_tokens_done_in_order(client, monkeypatch):
    monkeypatch.setattr(config, "STREAM_DELAY_MS", 2)   # small pause so TPOT is measurable
    events, r = read_sse(client, "How do I roll back a bad Cloud Run release?")
    kinds = [e for e, _ in events]
    assert kinds[0] == "start" and kinds[1] == "sources" and kinds[-1] == "done"
    assert kinds.count("token") > 5
    done = events[-1][1]
    assert done["answer"] == "".join(d["t"] for e, d in events if e == "token")
    m = done["metrics"]
    assert m["ttfb_ms"] <= m["ttft_ms"] <= m["e2e_ms"]
    assert m["tpot_ms"] > 0 and m["tokens_per_s"] > 0
    assert r.headers["x-trace-id"] == done["trace_id"] == events[0][1]["trace_id"]


def test_stream_trace_has_the_full_lifecycle(client):
    events, _ = read_sse(client, "How do I roll back a bad Cloud Run release?")
    tid = events[-1][1]["trace_id"]
    t = client.get(f"/api/traces/{tid}").json()
    assert t["kind"] == "ask_stream" and t["status"] == "ok"
    spans = {s["name"]: s for s in t["spans"]}
    assert {"retrieve", "embed_query", "vector_search", "build_prompt", "llm", "llm.prefill", "llm.decode"} <= set(spans)
    assert spans["embed_query"]["parent"] == "retrieve" and spans["llm.decode"]["parent"] == "llm"
    assert spans["llm.prefill"]["end_ms"] == spans["llm.decode"]["start_ms"]      # prefill ends at the first token
    assert [e["name"] for e in t["events"]] == ["first_byte", "first_token", "done"]
    assert len(t["token_times"]) == sum(1 for e, _ in events if e == "token")
    assert t["attrs"]["question"].startswith("How do I roll back")


def test_off_topic_stream_skips_the_model(client):
    events, _ = read_sse(client, "What is the capital of France?")
    assert events[1][1]["sources"] == []
    tid = events[-1][1]["trace_id"]
    t = client.get(f"/api/traces/{tid}").json()
    assert t["status"] == "not_found" and t["attrs"]["llm_skipped"] is True
    assert "llm" not in {s["name"] for s in t["spans"]}


def test_stream_error_becomes_an_error_event_and_a_failed_trace(client, monkeypatch):
    def broken(question, passages):
        raise LLMError("Gemini call failed (429): Resource exhausted")
        yield  # pragma: no cover  (makes this a generator)

    monkeypatch.setattr(client.app.state.rag.writer, "stream", broken)
    events, _ = read_sse(client, "How do I roll back a bad Cloud Run release?")
    assert events[-1][0] == "error" and "429" in events[-1][1]["detail"]
    t = client.get(f"/api/traces/{events[-1][1]['trace_id']}").json()
    assert t["status"] == "error" and "429" in t["error"]


# ----------------------------------------------------------------------------- classic + metrics
def test_non_streamed_ask_has_ttfb_and_ttft_equal_to_e2e(client):
    r = client.post("/api/ask", json={"question": "Do Docker Spaces need a paid plan?"})
    m = r.json()["metrics"]
    assert m["ttfb_ms"] == m["ttft_ms"] == m["e2e_ms"]
    assert m["model_ttft_ms"] < m["e2e_ms"]               # the model's first token came much earlier
    assert r.headers["x-trace-id"] == r.json()["trace_id"]


def test_traces_list_uses_a_since_cursor(client):
    client.post("/api/ask", json={"question": "What is Cloud Run?"})
    first = client.get("/api/traces").json()["traces"]
    assert len(first) == 1
    newest = first[0]["started_ts"]
    assert client.get(f"/api/traces?since={newest}").json()["traces"] == []


def test_client_metrics_are_attached_to_the_trace(client):
    tid = client.post("/api/ask", json={"question": "What is Cloud Run?"}).json()["trace_id"]
    ok = client.post(f"/api/traces/{tid}/client", json={"ttfb_ms": 40, "ttft_ms": 120, "e2e_ms": 900, "streamed": True, "chunks": 33})
    assert ok.status_code == 204
    assert client.get(f"/api/traces/{tid}").json()["client"]["ttft_ms"] == 120
    assert client.post("/api/traces/nope/client", json={"e2e_ms": 1}).status_code == 404
    assert client.post(f"/api/traces/{tid}/client", json={"e2e_ms": -5}).status_code == 422


def test_rejected_and_successful_uploads_are_traced(client):
    client.post("/api/documents", files={"file": ("a.docx", b"x" * 50, "application/octet-stream")})
    up = client.post("/api/documents", files={"file": ("note.md", b"# Note\n\nSome text that is long enough to index.", "text/markdown")})
    traces = client.get("/api/traces").json()["traces"]
    rejected = next(t for t in traces if t["status"] == "client_error")
    assert rejected["kind"] == "ingest" and "PDF, TXT or MD" in rejected["error"]
    ok = client.get(f"/api/traces/{up.json()['trace_id']}").json()
    assert [s["name"] for s in ok["spans"]] == ["receive_upload", "extract", "chunk", "embed_chunks", "store_file", "index"]


def test_admin_token_protects_traces_but_not_the_browser_report(client, monkeypatch):
    tid = client.post("/api/ask", json={"question": "What is Cloud Run?"}).json()["trace_id"]
    monkeypatch.setattr(config, "ADMIN_TOKEN", "s3cret")
    assert client.get("/api/traces").status_code == 401
    assert client.get("/api/traces", headers={"X-Admin-Token": "s3cret"}).status_code == 200
    assert client.post(f"/api/traces/{tid}/client", json={"e2e_ms": 10}).status_code == 204


def test_question_text_can_be_left_out_of_traces(client, monkeypatch):
    monkeypatch.setattr(config, "TRACE_QUESTION_CHARS", 0)
    tid = client.post("/api/ask", json={"question": "My private question about leave"}).json()["trace_id"]
    assert "question" not in client.get(f"/api/traces/{tid}").json()["attrs"]


def test_log_line_carries_the_cloud_trace_id(client, monkeypatch):
    monkeypatch.setattr(config, "GOOGLE_CLOUD_PROJECT", "demo-proj")
    from app.logging_setup import JsonFormatter
    from app.main import log

    buf = io.StringIO()
    h = logging.StreamHandler(buf)
    h.setFormatter(JsonFormatter())
    log.addHandler(h)
    try:
        client.post("/api/ask", json={"question": "What is Cloud Run?"}, headers={"traceparent": TRACEPARENT})
    finally:
        log.removeHandler(h)
    line = next(json.loads(l) for l in buf.getvalue().splitlines() if '"request_trace"' in l)
    assert line["logging.googleapis.com/trace"] == "projects/demo-proj/traces/4bf92f3577b34da6a3ce929d0e0e4736"
    assert line["logging.googleapis.com/spanId"] == "00f067aa0ba902b7"
    assert "ttft_ms" in line["metrics"] and "token_times" not in line


# ----------------------------------------------------------------------------- units
def test_parse_trace_header_both_formats():
    assert parse_trace_header({"traceparent": TRACEPARENT}) == ("4bf92f3577b34da6a3ce929d0e0e4736", "00f067aa0ba902b7")
    assert parse_trace_header({"x-cloud-trace-context": "4BF92F3577B34DA6A3CE929D0E0E4736/12345;o=1"}) == ("4bf92f3577b34da6a3ce929d0e0e4736", "12345")
    assert parse_trace_header({"traceparent": "garbage"}) == (None, None)


def test_cost_estimate_uses_token_counts(monkeypatch):
    monkeypatch.setattr(config, "PRICE_INPUT_PER_M", 0.30)
    monkeypatch.setattr(config, "PRICE_OUTPUT_PER_M", 2.50)
    t = RequestTrace("ask_stream", "/x")
    t.set(llm_billable=True, input_tokens=1_000_000, output_tokens=100_000, thinking_tokens=100_000)
    assert t.finish()["cost_usd"] == pytest.approx(0.30 + 0.50)


class FakeStreamModels:
    def __init__(self):
        self.config = None

    def generate_content_stream(self, model, contents, config):
        self.config = config
        yield NS(text="Use ", usage_metadata=None)
        yield NS(text="", usage_metadata=None)                     # metadata-only chunk
        yield NS(text="update-traffic [1].", usage_metadata=NS(prompt_token_count=800, candidates_token_count=6, thoughts_token_count=12))


def test_gemini_stream_yields_text_then_usage(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_THINKING_LEVEL", "low")
    models = FakeStreamModels()
    w = GeminiWriter("p", "global", "gemini-3.5-flash-lite", client=NS(models=models))
    out = list(w.stream("q", [{"doc_name": "a", "text": "t"}]))
    assert out == [("text", "Use "), ("text", "update-traffic [1]."),
                   ("usage", {"input_tokens": 800, "output_tokens": 6, "thinking_tokens": 12})]
    assert str(models.config.thinking_config.thinking_level).lower().endswith("low")


def test_firestore_trace_store_sets_ttl_and_queries_with_a_cursor():
    calls = {}

    class Q:
        def where(self, filter):
            calls["filter"] = (filter.field_path, filter.op_string, filter.value)
            return self

        def order_by(self, field, direction):
            calls["order"] = (field, direction)
            return self

        def limit(self, n):
            calls["limit"] = n
            return self

        def stream(self):
            return [NS(to_dict=lambda: {"id": "t1", "started_ts": 5.0, "expire_at": "x"})]

        def document(self, id_):
            return NS(set=lambda d: calls.__setitem__("saved", d))

    store = FirestoreTraceStore("p", "(default)", ttl_days=7, client=NS(collection=lambda name: Q()))
    store.save({"id": "t1", "started_ts": 5.0})
    assert "expire_at" in calls["saved"]
    assert store.list(since_ts=4.0, limit=50) == [{"id": "t1", "started_ts": 5.0}]   # expire_at stripped
    assert calls["filter"] == ("started_ts", ">", 4.0) and calls["limit"] == 50
    assert calls["order"][0] == "started_ts"


def test_gemini_stream_through_the_api_records_tokens_and_cost(client, monkeypatch):
    """End to end with a fake Gemini: real token counts flow into TPOT and the cost estimate."""
    w = GeminiWriter("p", "global", "gemini-3.5-flash-lite", client=NS(models=FakeStreamModels()))
    monkeypatch.setattr(client.app.state.rag, "writer", w)
    events, _ = read_sse(client, "How do I roll back a bad Cloud Run release?")
    done = events[-1][1]
    assert done["answer"] == "Use update-traffic [1]."
    assert done["usage"] == {"input_tokens": 800, "output_tokens": 6, "thinking_tokens": 12}
    assert done["metrics"]["cost_usd"] == pytest.approx((800 * 0.30 + 18 * 2.50) / 1e6)

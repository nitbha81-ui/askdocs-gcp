"""
AskDocs - a small RAG app on Google Cloud, with streaming and request tracing
=============================================================================
Upload PDFs or notes, then ask questions. Answers come only from your documents,
with numbered citations you can open.

    Cloud Run         runs this FastAPI app (and serves the web UI and the dashboard)
    Cloud Storage     keeps the original uploaded files
    Vertex AI         gemini-embedding-001 turns text into vectors;
                      Gemini writes the answer, streamed token by token
    Firestore         stores chunks and vectors and finds the nearest ones (vector
                      search); also keeps recent request traces for the dashboard
    Cloud Logging     one JSON line per request trace, linked to Cloud Run's own trace
    Cloud Monitoring  optional charts of TTFT / TPOT / E2E built from those log lines

Run locally, free, no account:   fastapi dev app/main.py   ->  http://127.0.0.1:8000
                                 the dashboard:                http://127.0.0.1:8000/dashboard
Deploy to Google Cloud:          bash scripts/setup_gcp.sh, then bash scripts/deploy.sh

NEW in this version
  POST /api/ask/stream        the answer as Server-Sent Events (start, sources, token..., done)
  GET  /api/traces            recent request traces (the dashboard polls this with ?since=)
  GET  /api/traces/{id}       one trace: spans, events, metrics
  POST /api/traces/{id}/client  the browser reports what IT measured (TTFB, TTFT, E2E)
  GET  /dashboard             the request lifecycle dashboard
"""

import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import config
from app.embeddings import EmbeddingError, make_embedder
from app.extract import SUPPORTED, ExtractError, extension
from app.filestore import make_filestore
from app.llm import LLMError, make_writer
from app.logging_setup import setup_logging
from app.observability import Recorder, RequestTrace, instance_info, make_trace_store, to_json_safe
from app.rag import RAG
from app.vectorstore import StoreError, make_store

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "sample_docs"
log = setup_logging(config.LOG_LEVEL)

# Errors we expect from the cloud services, each turned into a clear 503 for the user.
SERVICE_ERRORS = (EmbeddingError, LLMError, StoreError)


def seed_samples(rag: RAG, trace: RequestTrace | None = None) -> list[dict]:
    """Load the bundled course notes, skipping any already loaded (by file name)."""
    loaded = []
    for path in sorted(SAMPLES.glob("*.md")):
        if rag.store.find_by_name(path.name):
            continue
        loaded.append(rag.ingest(path.name, path.read_bytes(), trace))
    return loaded


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.rag = RAG(make_embedder(), make_store(), make_filestore(), make_writer(), log)
    app.state.recorder = Recorder(make_trace_store(), log)
    log.info("AskDocs started", extra={"fields": {
        "embeddings": config.EMBEDDINGS, "vector_store": config.VECTOR_STORE,
        "file_store": config.FILE_STORE, "llm": config.LLM, "trace_store": config.TRACE_STORE,
        **instance_info()}})
    if config.SEED_ON_START and app.state.rag.store.count_chunks() == 0:
        seed_samples(app.state.rag)
    yield


app = FastAPI(title="AskDocs: RAG on Google Cloud", version=config.APP_VERSION, lifespan=lifespan)


# ----------------------------------------------------------------------------- access log
@app.middleware("http")
async def log_requests(request: Request, call_next):
    """A short access-log line for every API call.

    Watch out: for a STREAMING response, call_next returns as soon as the headers are
    ready, long before the last token. So latency_ms here is "time to response headers",
    not the full answer time. The request trace (observability.py) measures the real
    end-to-end time. This is a classic trap when people first add streaming.
    """
    start = time.perf_counter()
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/api") or path == "/health":
        ms = round((time.perf_counter() - start) * 1000, 1)
        # The dashboard polls /api/traces every few seconds; log those at DEBUG so they
        # don't drown the interesting lines (and don't add to the logging bill).
        level = "debug" if path.startswith("/api/traces") and response.status_code < 400 else (
            "warning" if response.status_code >= 400 else "info")
        getattr(log, level)(f"{request.method} {path} -> {response.status_code}",
                            extra={"fields": {"path": path, "status": response.status_code, "headers_ms": ms}})
    return response


def rag(request: Request) -> RAG:
    return request.app.state.rag


def recorder(request: Request) -> Recorder:
    return request.app.state.recorder


def require_admin(x_admin_token: str | None = Header(default=None)):
    """If ADMIN_TOKEN is set, uploads, deletes, seeding AND the trace dashboard need the
    header X-Admin-Token. Traces contain users' questions, so they're admin-only too."""
    if config.ADMIN_TOKEN and x_admin_token != config.ADMIN_TOKEN:
        raise HTTPException(status_code=401, detail="This action needs the admin token (header X-Admin-Token).")


# ----------------------------------------------------------------------------- models
class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    top_k: int | None = Field(default=None, ge=1, le=8)


class ClientMetrics(BaseModel):
    """What the browser measured with performance.now(): its view of the same request."""
    ttfb_ms: float | None = Field(default=None, ge=0, le=600_000)
    ttft_ms: float | None = Field(default=None, ge=0, le=600_000)
    e2e_ms: float | None = Field(default=None, ge=0, le=600_000)
    streamed: bool = True
    chunks: int | None = Field(default=None, ge=0, le=100_000)


# ----------------------------------------------------------------------------- basic routes
@app.get("/health")
def health():
    return {"status": "ok"}


@app.exception_handler(StoreError)
async def store_error(request: Request, exc: StoreError):
    log.error("vector store error", extra={"fields": {"path": request.url.path, "error": str(exc)}})
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.get("/api/info")
def info(r: RAG = Depends(rag), rec: Recorder = Depends(recorder)):
    return {
        "app": config.APP_NAME, "version": config.APP_VERSION,
        "revision": os.getenv("K_REVISION", "local"),
        "backends": {"embeddings": r.embedder.name, "vector_store": r.store.name,
                     "file_store": r.files.name, "llm": r.writer.name, "traces": rec.store.name},
        "documents": len(r.store.list_documents()), "chunks": r.store.count_chunks(),
        "admin_token_required": bool(config.ADMIN_TOKEN), "max_upload_mb": config.MAX_UPLOAD_MB,
        "top_k": config.TOP_K, "min_score": config.MIN_SCORE,
        "instance": instance_info(),
    }


@app.get("/api/documents")
def list_documents(r: RAG = Depends(rag)):
    return {"documents": r.store.list_documents()}


# ----------------------------------------------------------------------------- traced work routes
# Pattern used by every route below:
#   1. create a RequestTrace (it reads the Cloud Trace header for log correlation)
#   2. do the work inside spans
#   3. rec.record(trace, status) exactly once: finish -> one JSON log line -> trace store
# Even rejected requests (wrong file type, duplicate) are recorded, as client_error, so the
# dashboard really shows every request.

@app.post("/api/documents", status_code=201, dependencies=[Depends(require_admin)])
async def upload(request: Request, file: UploadFile = File(...), r: RAG = Depends(rag), rec: Recorder = Depends(recorder)):
    trace = RequestTrace("ingest", "/api/documents", request.headers)
    name = os.path.basename(file.filename or "")
    trace.set(doc=name)

    def fail(status_code: int, detail: str):
        rec.record(trace, "client_error" if status_code < 500 else "error", detail)
        raise HTTPException(status_code=status_code, detail=detail)

    if extension(name) not in SUPPORTED:
        fail(415, "Upload a PDF, TXT or MD file.")
    with trace.span("receive_upload") as a:
        data = await file.read()
        a["bytes"] = len(data)
    if len(data) > config.MAX_UPLOAD_MB * 1024 * 1024:
        fail(413, f"Files up to {config.MAX_UPLOAD_MB:g} MB, please.")
    if r.store.find_by_name(name):
        fail(409, f"'{name}' is already loaded. Delete it first to re-upload.")
    try:
        out = r.ingest(name, data, trace)
    except ExtractError as exc:
        fail(400, str(exc))
    except SERVICE_ERRORS as exc:
        fail(503, str(exc))
    rec.record(trace, "ok")
    return out


@app.delete("/api/documents/{doc_id}", dependencies=[Depends(require_admin)])
def delete(doc_id: str, request: Request, r: RAG = Depends(rag), rec: Recorder = Depends(recorder)):
    trace = RequestTrace("delete", "/api/documents/{id}", request.headers)
    out = r.delete(doc_id, trace)
    if not out:
        rec.record(trace, "client_error", "No document with that id.")
        raise HTTPException(status_code=404, detail="No document with that id.")
    rec.record(trace, "ok")
    return out


@app.post("/api/seed", dependencies=[Depends(require_admin)])
def seed(request: Request, r: RAG = Depends(rag), rec: Recorder = Depends(recorder)):
    trace = RequestTrace("seed", "/api/seed", request.headers)
    try:
        loaded = seed_samples(r, trace)
    except SERVICE_ERRORS as exc:
        rec.record(trace, "error", str(exc))
        raise HTTPException(status_code=503, detail=str(exc))
    trace.set(loaded=len(loaded), chunks=sum(d["chunks"] for d in loaded))
    rec.record(trace, "ok")
    return {"loaded": [d["name"] for d in loaded], "chunks": sum(d["chunks"] for d in loaded)}


@app.post("/api/ask")
def ask(body: AskRequest, request: Request, r: RAG = Depends(rag), rec: Recorder = Depends(recorder)):
    """Classic request/response: the browser sees nothing until the whole answer is ready."""
    trace = RequestTrace("ask", "/api/ask", request.headers, question=body.question)
    try:
        out = r.answer(body.question.strip(), body.top_k, trace)
    except SERVICE_ERRORS as exc:
        rec.record(trace, "error", str(exc))
        raise HTTPException(status_code=503, detail=str(exc))
    rec.record(trace, "not_found" if trace.attrs.get("answer_status") == "not_found" else "ok")
    out["metrics"] = trace.metrics
    return JSONResponse(out, headers={"X-Trace-Id": trace.id})


# ----------------------------------------------------------------------------- streaming
def sse(event: str, data) -> str:
    """One Server-Sent Event. The format is plain text: an "event:" line, a "data:" line,
    then a blank line that ends the event. Browsers and curl both understand it."""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.post("/api/ask/stream")
def ask_stream(body: AskRequest, request: Request, r: RAG = Depends(rag), rec: Recorder = Depends(recorder)):
    """The answer as a stream of Server-Sent Events:

        event: start     {"trace_id": ...}                 sent before any work (TTFB)
        event: sources   {"sources": [...]}                after retrieval
        event: token     {"t": "Cloud Run "}               many times, as Gemini writes
        event: done      {"answer", "cited", "metrics"}    the end, with TTFT/TPOT/E2E
        event: error     {"detail": ...}                   instead of done, if something failed

    Why SSE and not WebSockets? The answer flows one way (server -> browser), SSE is plain
    HTTP (works through Cloud Run, Hugging Face's proxy and curl with no extra setup), and
    each event is human-readable, which helps when teaching and debugging.

    Why POST? The question goes in a JSON body. The browser's EventSource API only does
    GET, so the page reads the stream with fetch() and a ReadableStream instead.
    """
    trace = RequestTrace("ask_stream", "/api/ask/stream", request.headers, question=body.question)
    question = body.question.strip()

    def events():
        # A plain (sync) generator: Starlette runs each next() in a worker thread, so the
        # blocking Gemini/Firestore calls inside never block the server's event loop.
        recorded = False
        try:
            for kind, payload in r.answer_events(question, trace, body.top_k):
                if kind == "start":
                    trace.event("first_byte")      # this yield is the first byte of the body
                    yield sse("start", payload)
                elif kind == "token":
                    yield sse("token", {"t": payload})
                elif kind == "done":
                    # Compute the metrics BEFORE sending "done", so the browser gets them...
                    status = "not_found" if trace.attrs.get("answer_status") == "not_found" else "ok"
                    trace.finish(status)
                    yield sse("done", {**payload, "trace_id": trace.id, "metrics": trace.metrics})
                    # ...and store the trace AFTER, while the response is still open. On Cloud Run
                    # (request-based billing) CPU is throttled once a response ends, so writing to
                    # Firestore in a background task after the response could stall. This way the
                    # write happens inside the request, but after the user already has the answer.
                    rec.record(trace, status)
                    recorded = True
                else:
                    yield sse(kind, payload)
        except SERVICE_ERRORS as exc:
            rec.record(trace, "error", str(exc))
            recorded = True
            yield sse("error", {"detail": str(exc), "trace_id": trace.id})
        except Exception as exc:  # unexpected: log it fully, tell the user briefly
            log.exception("stream failed", extra={"fields": {"trace_id": trace.id}})
            rec.record(trace, "error", f"{type(exc).__name__}: {exc}")
            recorded = True
            yield sse("error", {"detail": "Internal error while answering.", "trace_id": trace.id})
        finally:
            # The browser closed the tab or pressed Stop mid-answer: still record what happened.
            if not recorded:
                rec.record(trace, "cancelled", "client disconnected before the answer finished")

    return StreamingResponse(events(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",       # never cache a live stream
        "X-Accel-Buffering": "no",         # ask proxies (nginx-style) not to buffer it
        "X-Trace-Id": trace.id,
    })


# ----------------------------------------------------------------------------- traces API
@app.get("/api/traces", dependencies=[Depends(require_admin)])
def list_traces(since: float = Query(default=0.0, ge=0), limit: int = Query(default=100, ge=1, le=500),
                rec: Recorder = Depends(recorder)):
    """Traces newer than `since` (a Unix timestamp), newest first. The dashboard sends the
    newest started_ts it already has, so each refresh fetches (and pays for) only new ones."""
    items = rec.store.list(since, limit)
    return {"traces": to_json_safe(items), "store": rec.store.name, "instance": instance_info(),
            "server_time": time.time(), "project": config.GOOGLE_CLOUD_PROJECT or None}


@app.get("/api/traces/{trace_id}", dependencies=[Depends(require_admin)])
def get_trace(trace_id: str, rec: Recorder = Depends(recorder)):
    t = rec.store.get(trace_id)
    if not t:
        raise HTTPException(status_code=404, detail="No trace with that id (it may have expired).")
    return to_json_safe(t)


@app.post("/api/traces/{trace_id}/client", status_code=204)
def client_metrics(trace_id: str, body: ClientMetrics, rec: Recorder = Depends(recorder)):
    """The browser posts its own timings after each answer. Open on purpose (the page has
    no token), but it can only attach numbers to an existing trace, and they're validated."""
    if not rec.store.add_client_metrics(trace_id, {**body.model_dump(), "reported_at": time.time()}):
        raise HTTPException(status_code=404, detail="No trace with that id.")


# ----------------------------------------------------------------------------- web pages
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/dashboard", include_in_schema=False)
def dashboard():
    return FileResponse(ROOT / "static" / "dashboard.html")

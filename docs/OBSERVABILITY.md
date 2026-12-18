# Streaming and observability in AskDocs

How AskDocs streams answers, how it follows every request from the first byte to the last token, what each metric means, and what it costs to run on Google Cloud.

Created by Vijay Kishor Singh.

## 1. Why stream?

A language model writes one token at a time. Without streaming, the server waits for the **last** token, then sends everything. The user stares at a spinner for the whole generation time.

With streaming, each piece of text is sent the moment the model produces it. The **total** time barely changes. What changes is the **wait before anything appears**: it drops from "the whole answer" to "the time to the first token".

```
Not streamed   |---- retrieval ----|---- model thinking ----|---- model writing ----|█ answer appears
Streamed       |---- retrieval ----|---- model thinking ----|█ █ █ █ █ █ █ █ █ █ █ █ █ (words appear as written)
               0                                            TTFT                     E2E
```

The UI has a **Stream the answer** switch. Ask the same question with it on and off: the browser's TTFT is a fraction of E2E when on, and equal to E2E when off.

### How it's built

| Layer | What happens | Where |
|---|---|---|
| Model | `client.models.generate_content_stream(...)` returns partial responses as Gemini produces them. The last one carries the token counts. | `app/llm.py` → `GeminiWriter.stream` |
| Pipeline | `answer_events()` is a Python generator. It yields `start`, `sources`, then each `token`, then `done`. | `app/rag.py` |
| HTTP | `StreamingResponse` turns each event into a Server-Sent Event: `event: token` + `data: {"t": "..."}` + a blank line. | `app/main.py` → `/api/ask/stream` |
| Browser | `fetch()` + `response.body.getReader()` reads the bytes, splits at blank lines, renders each token. (`EventSource` only supports GET; our question is a POST body.) | `static/index.html` |

**Why SSE and not WebSockets?** The answer flows one way. SSE is plain HTTP, so it works through Cloud Run, the Hugging Face proxy and `curl -N` with no extra setup, and every event is readable text.

**Offline mode** has no model, so the extractive writer "streams" its answer word by word, `STREAM_DELAY_MS` (25 ms) apart. The pacing is simulated. The pipeline, events, UI and metrics are the real ones.

## 2. The metrics

All server times come from `time.perf_counter()`, a monotonic clock, in milliseconds from when our code starts handling the request.

| Metric | Definition | Why it matters |
|---|---|---|
| **TTFB**, time to first byte | request start → first byte of the body | With streaming we send a `start` event at once, so TTFB is tiny and the browser knows the request is alive. Without streaming, TTFB = E2E. |
| **TTFT**, time to first token | request start → first answer token sent to the user | The wait users *feel*. Retrieval plus the model's prefill (and thinking). For non-streamed requests the user sees the first token only at the end, so TTFT = E2E. |
| **model TTFT** | LLM call start → first token | The model's share of TTFT: network, prompt processing, thinking. `GEMINI_THINKING_LEVEL=low` shrinks it. |
| **TPOT**, time per output token | (last token − first token) ÷ (output tokens − 1) | Writing speed once it starts. 20 ms/token ≈ 50 tokens/s, faster than people read. |
| **tokens/s** | (output tokens − 1) ÷ decode time | The same thing as a rate. |
| **E2E**, end to end | request start → response finished | ≈ TTFT + TPOT × (tokens − 1). |
| **retrieval** | embed_query + vector_search | RAG's own overhead before the model starts. |
| **cost (est.)** | input tokens × input price + (output + thinking tokens) × output price (+ embedding tokens) | Prices come from `PRICE_*_PER_M`; check the current Vertex AI price list. |
| **cold start** | the first request a new instance records | The container start happens *before* our timer, so look at the **browser** numbers for these rows. |

Gemini sends text in chunks that can hold several tokens. We timestamp each chunk and use the API's exact output-token count, so TPOT is the average gap per token across the stream.

### Server view vs browser view

The page measures the same request with `performance.now()`: browser TTFB, TTFT and E2E. It posts them to `POST /api/traces/{id}/client`, and the dashboard shows both side by side.

**Browser − server** ≈ network round trips plus everything before our code ran: Google's front end, Cloud Run's routing and, for a cold start, the container start. That gap is invisible from inside the app, and it's often the biggest surprise in a demo.

## 3. A request's lifecycle

Every ask, upload, delete and seed creates one `RequestTrace` (`app/observability.py`). For a streamed answer:

```
request (ask_stream)                         events: first_byte ▏first_token ▏done
├── retrieve
│   ├── embed_query      Vertex AI gemini-embedding-001 (one call)
│   └── vector_search    Firestore find_nearest, cosine, k=4
├── build_prompt
└── llm                  Gemini, streamed
    ├── llm.prefill      call start → first token  (reading the prompt + thinking)
    └── llm.decode       first token → last token  (each chunk timestamped)
```

Uploads record `receive_upload → extract → chunk → embed_chunks → store_file → index`. Rejected requests (wrong file type, duplicate, unknown id) are recorded too, as `client_error`, so the dashboard really shows every request.

The names follow OpenTelemetry's model: a trace made of spans, with attributes and events. Moving to OpenTelemetry later changes the plumbing, not the concepts.

### Where each trace goes

1. **Cloud Logging.** One JSON line, `jsonPayload.event = "request_trace"`, with every metric and span. Cloud Run sends stdout to Cloud Logging automatically. The line carries `logging.googleapis.com/trace`, built from the `traceparent` / `X-Cloud-Trace-Context` header Google's front end adds. The Logs Explorer and Trace Explorer therefore show it alongside Cloud Run's own request span, with no tracing SDK.
2. **The trace store** behind `/dashboard`:
   - `TRACE_STORE=memory`: a ring buffer of the newest 500 traces inside the instance. Free, but each instance has its own.
   - `TRACE_STORE=firestore` (set by `deploy.sh`): the `traces` collection, shared by every instance. Each document has `expire_at`, and a TTL policy deletes it after `TRACE_TTL_DAYS`.

The trace is stored **after** the `done` event is sent but **before** the response closes. On Cloud Run with request-based billing, CPU is throttled once the response ends, so a background write after the response could stall. Writing inside the response keeps it reliable without delaying the answer.

Storing traces is best-effort: if Firestore fails, the error is logged and the user still gets the answer.

## 4. The dashboard (`/dashboard`)

- **Tiles:** requests, error rate, and p50/p95 of TTFB, TTFT, browser TTFT, TPOT and E2E, plus output tokens, estimated cost and cold starts. p50 is the typical request; p95 is the slow tail users remember.
- **Latency per request:** server TTFT, server E2E and browser TTFT over time. Click a point to open that request.
- **Where the time goes:** retrieval, time until first token, writing and other, for recent answers.
- **Every request:** the table. Click a row for its waterfall:
  - every span on one time axis, with event ticks;
  - a white tick on `llm.decode` for each streamed chunk;
  - a purple "browser's view" row;
  - server vs browser numbers, facts (revision, instance, model, scores, tokens);
  - links to Cloud Logging and to Cloud Run's trace in the console;
  - the raw JSON.
- **Live:** polls every 5 s and pauses while the tab is hidden. `/dashboard#TRACE_ID` opens one request directly; the app's "see this request's full lifecycle" link uses it.

If `ADMIN_TOKEN` is set, the dashboard asks for it, because traces contain users' questions. `TRACE_QUESTION_CHARS=0` stops recording question text altogether.

## 5. Cloud Monitoring (optional, `scripts/setup_observability.sh`)

Run once after `setup_gcp.sh`. In PowerShell: `. .\scripts\env.ps1` then `.\scripts\setup_observability.ps1`. It creates:

1. **The TTL policy** on `traces.expire_at`.
2. **Six log-based metrics** read from the `request_trace` lines (`observability/log_metrics/*.json`):
   - distributions: `askdocs_ttfb_ms`, `askdocs_ttft_ms`, `askdocs_tpot_ms`, `askdocs_e2e_ms`, `askdocs_output_tokens`;
   - a count: `askdocs_requests`, by kind, status and cold start.

   The app already writes the numbers, so Cloud Monitoring charts their percentiles with no code change. They count only lines written **after** they're created, so run the script before the demo.
3. **A Cloud Monitoring dashboard**, "AskDocs: request lifecycle" (`observability/monitoring_dashboard.json`). It shows our percentiles next to Cloud Run's built-in request count, request latency and instance count.

The metric filters and dashboard assume the service is called `askdocs`. The scripts rewrite the metric filters if `SERVICE` in `env.sh` differs; the dashboard JSON's Cloud Run charts would need the same edit.

## 6. What it costs

Everything here was chosen to stay inside free tiers for a class.

| Piece | Volume per request | Pricing | A class demo |
|---|---|---|---|
| JSON trace log line | ~2–4 KB | Cloud Logging has a monthly free ingestion allotment | far below it |
| Firestore trace | 1 write, +1 when the browser reports | Free tier: 50,000 reads, 20,000 writes and 20,000 deletes per day | far below it |
| Dashboard refresh | 1 read per refresh when nothing is new (the `since` cursor) | same free tier | ~720 reads per hour with the tab open |
| TTL deletes | 1 per trace, after 7 days | No free tier; about $0.01 per 100,000 | fractions of a cent |
| Log-based metrics | a few points per minute | Monitoring data has a monthly free allotment | far below it |
| Monitoring dashboard | — | free | $0 |
| Alerting policies | not created | they carry a monthly charge per condition | $0 |
| Cloud Trace | nothing exported by us | Cloud Run's own request traces | $0 |

The model calls cost far more than the observability, and they're tiny: a few hundred input tokens and ~100–200 output tokens per answer on Gemini 3.5 Flash-Lite.

## 7. Moving to OpenTelemetry later

For production, replace `RequestTrace` with OpenTelemetry:

- `opentelemetry-instrumentation-fastapi` creates the request span;
- `tracer.start_as_current_span("vector_search")` replaces `trace.span(...)`;
- `span.add_event("first_token")` replaces `trace.event(...)`;
- the Cloud Trace exporter sends spans to Cloud Trace.

Cloud Trace's waterfall then replaces the dashboard's, at the price of more dependencies and per-span ingestion cost. The metric definitions in section 2 stay exactly the same.

## 8. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Tokens arrive all at once | Something is buffering. Test with `curl -N -X POST $URL/api/ask/stream ...`. Avoid proxies that buffer responses, and keep Cloud Run's default HTTP/1 connection to the container. |
| `/dashboard` misses requests | `TRACE_STORE=memory` is per instance; use `firestore` on Cloud Run. |
| Browser numbers missing on a row | The browser posts them right after `done`; the dashboard re-reads recent rows for a minute. Closed tabs can't report. |
| COLD row has a small server TTFT but a large browser TTFT | That's the cold start: the container started before our timer. Exactly what this view is for. |
| Monitoring charts empty | Metrics only count lines written after they were created, and take a minute or two to appear. |
| 401 on `/dashboard` | `ADMIN_TOKEN` is set: paste it into the box at the top right. |

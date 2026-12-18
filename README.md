# AskDocs: a small RAG app on Google Cloud

Upload PDFs or notes, ask questions, and get answers **only from your documents**, with numbered citations you can click to see the passage. Built to demo retrieval-augmented generation (RAG) end to end on Google Cloud, and to run free on a laptop first.

Created by Vijay Kishor Singh for the course *Deploying GenAI Apps via Hugging Face Spaces and Introduction to GCP*.

## What runs where

```
                   ┌───────────── Cloud Run: askdocs (FastAPI + web UI) ─────────────┐
 Browser ──HTTPS──▶│                                                                  │
                   │  INGEST  upload ─▶ extract text ─▶ chunk ─▶ embed ─▶ store        │
                   │  ANSWER  question ─▶ embed ─▶ nearest chunks ─▶ prompt ─▶ answer │
                   └──────┬──────────────┬──────────────────┬──────────────┬──────────┘
                          │              │                  │              │
                Cloud Storage     Vertex AI            Firestore      Cloud Logging
                original files    gemini-embedding-001 documents +    one JSON line per
                gs://…-askdocs    (768-dim vectors)    chunk vectors, request, ingest
                                  Gemini 3.5 Flash-Lite find_nearest   and answer
                                  (writes the answer)  (vector search)
```

| Part | Google Cloud service | Offline stand-in (default locally) | Setting |
|---|---|---|---|
| Serve the app and UI | Cloud Run | `fastapi dev` | — |
| Keep uploaded files | Cloud Storage | a local folder | `FILE_STORE=gcs` / `local` |
| Text → vectors | Vertex AI `gemini-embedding-001` | word-hash vectors | `EMBEDDINGS=vertex` / `hash` |
| Store and search vectors | Firestore vector search | in-memory list | `VECTOR_STORE=firestore` / `memory` |
| Write the answer | Gemini on Vertex AI | extractive sentence picker | `LLM=gemini` / `offline` |
| Identity | Service account `askdocs-sa`, no API keys | — | — |
| Observability | Cloud Logging (JSON logs), Cloud Monitoring | terminal | — |

Why Firestore and not Vertex AI Vector Search? Firestore vector search is serverless with a free tier, so an idle demo costs nothing. Vertex AI Vector Search is built for millions of vectors and low latency, but its index endpoint is billed while it's deployed. Mention it as the next step when the corpus grows.

## NEW: streaming answers and a request lifecycle dashboard

- **Streaming.** Answers arrive token by token over Server-Sent Events (`POST /api/ask/stream`), so the first words appear after the time-to-first-token instead of after the whole answer. A switch in the UI turns streaming off, so students can *feel* the difference on the same question.
- **Every request traced.** Each ask, upload, delete and seed records its spans (embed, vector search, model prefill, model decode…), events (first byte, first token, done) and metrics: **TTFB, TTFT, model TTFT, TPOT, tokens/s, E2E, retrieval time, tokens and estimated cost**, plus cold start, instance and revision. The browser reports what *it* measured too, so you can compare the user's view with the server's.
- **`/dashboard`.** p50/p95 tiles, latency over time, "where the time goes", a table of every request, and a waterfall for any request with each streamed chunk marked.
- **Google Cloud native, nearly free.** One JSON log line per request goes to Cloud Logging, linked to Cloud Run's own trace. Traces for the dashboard go to Firestore and are deleted by a TTL policy after 7 days. Optional log-based metrics feed a Cloud Monitoring dashboard (`scripts/setup_observability.sh`).

How it works, what each metric means and what it costs: **`docs/OBSERVABILITY.md`**.

## 1. Run it locally (free, no account)

```bash
pip install -r requirements.txt
fastapi dev app/main.py          # http://127.0.0.1:8000
```

The six sample documents in `sample_docs/` (course notes on Cloud Run, deployment, Spaces, Vertex AI and IAM, storage and logs, costs) load automatically. Try the example questions, then drag in your own PDF.

Offline mode retrieves by **shared words**, so a question like "How does Cloud Run call Gemini without an API key?" may pick the wrong passage. That's on purpose: it sets up the "aha" when you switch to Vertex AI embeddings, which retrieve by **meaning**.

Tests (offline, with fake Google clients for the cloud adapters):

```bash
pip install pytest reportlab
pytest -q                        # 41 tests
```

## 2. Deploy to Google Cloud

You need: the gcloud CLI logged in (`gcloud auth login`), a project with billing enabled (the free trial works), and Docker (or set `USE_CLOUD_BUILD=1` to build on Google's machines).

```bash
# 1. Set your project ID
nano scripts/env.sh              # PROJECT_ID="your-project-id"

# 2. One-time setup: APIs, Firestore + vector index, bucket, service account (safe to re-run)
bash scripts/setup_gcp.sh

# 3. Wait for the vector index to be READY (2-5 minutes the first time)
gcloud firestore indexes composite list

# 4. Build, push, deploy
bash scripts/deploy.sh 1.0

# 5. Load the samples and ask a question against the live service (includes a streamed answer)
bash scripts/smoke_test.sh

# 6. NEW, once: TTL policy for traces, log-based metrics, Cloud Monitoring dashboard
bash scripts/setup_observability.sh          # PowerShell: . .\scripts\env.ps1; .\scripts\setup_observability.ps1
```

`deploy.sh` prints the URL. Open it in a browser: the header chips now say **gemini-embedding-001**, **Firestore vector search**, **Cloud Storage** and **gemini-3.5-flash-lite**.

**Optional: protect uploads.** Anyone with the URL can ask questions. To stop strangers uploading or deleting during a public demo:

```bash
export ADMIN_TOKEN=$(openssl rand -hex 12); echo $ADMIN_TOKEN
bash scripts/deploy.sh 1.1
```

The UI then shows a token box for uploads and deletes. (For production, keep the token in Secret Manager instead of an environment variable.)

## 2b. Step-by-step guides and Hugging Face Spaces

- `docs/DEPLOY_GCP_CLI.md`: every gcloud command the scripts run, one at a time, with a check after each step.
- `docs/DEPLOY_HF_SPACE.md`: the same Docker image on a Hugging Face Docker Space, offline (no keys) or connected to Vertex AI, Firestore and Cloud Storage.

```bash
bash scripts/deploy_hf.sh <hf-username>/askdocs          # offline mode
bash scripts/deploy_hf.sh <hf-username>/askdocs gcp      # uses the Google Cloud backends (needs a service account key)
```

## 3. A 10-minute demo script

1. **Show the problem (1 min).** Ask any LLM chat "What's our leave policy?". It can't know. RAG gives the model your documents at question time.
2. **Run it offline (2 min).** `fastapi dev app/main.py`. Ask "How do I roll back a bad Cloud Run release?". Watch the answer stream in and the live TTFB / TTFT / TPOT / E2E tiles fill. Click a citation number to jump to the passage.
   - **Streaming vs not (1 min).** Turn "Stream the answer" off and ask again: nothing appears until the end, and the browser's TTFT now equals E2E. Same total time, very different wait.
   - **The lifecycle (1 min).** Click "see this request's full lifecycle": the waterfall shows retrieve → embed_query → vector_search → llm.prefill → llm.decode, with a tick for every streamed chunk.
3. **Upload your own file (1 min).** Drag in a PDF (a policy, a syllabus). Ask about something only it contains. Then ask "What is the capital of France?": the app says it couldn't find that, which is the point.
4. **Show the weakness of keyword retrieval (1 min).** Ask "How does Cloud Run call Gemini without an API key?". Offline retrieval may cite the wrong document.
5. **Open the Cloud Run version (3 min).** Same question: Vertex AI embeddings find the IAM notes by meaning, and Gemini writes a fluent, cited answer. Point at the token counts.
6. **Look behind the scenes (2 min).**
   - Console → Firestore → `chunks`: each document has text and an `embedding` vector field.
   - Console → Cloud Storage → the bucket → `uploads/`: the original files.
   - Logs: `gcloud logging read 'jsonPayload.event="request_trace"' --limit 3 --format json`. One line per request, with all the metrics.
   - `/dashboard` on the live URL: real Gemini TTFT and TPOT, and the first request on a new instance marked COLD. Compare its browser TTFT with the server TTFT.
   - Cloud Monitoring → Dashboards → "AskDocs: request lifecycle" (after `setup_observability.sh`): the same TTFT/E2E percentiles from the log lines, next to Cloud Run's own request and instance charts.
   - IAM: the service account has exactly three roles, and there's no API key anywhere.

## 4. What it costs

A class demo stays inside the free tiers for Cloud Run, Firestore and Artifact Registry. The paid parts are tiny:

- **Embeddings:** the six sample documents are about 16 KB, roughly 4,000 tokens. Embedding them costs well under a cent.
- **Answers:** each question sends about 1,000–1,500 tokens of retrieved passages to Gemini 3.5 Flash-Lite and gets about 150 back. That's a small fraction of a cent per question.

Expect well under 1 US dollar for a full class, which the 300 USD free trial covers. Set a budget alert anyway, keep `--max-instances 3` and `--min-instances 0`, and run `bash scripts/teardown.sh` afterwards. Prices change; check the Vertex AI pricing page before class.

## 5. Settings

All settings are environment variables (see `app/config.py` and `.env.example`):

| Variable | Default | Notes |
|---|---|---|
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Model IDs retire; change without rebuilding: `gcloud run services update askdocs --update-env-vars GEMINI_MODEL=…` |
| `GEMINI_LOCATION` | `global` | |
| `EMBED_MODEL` / `EMBED_LOCATION` | `gemini-embedding-001` / `us-central1` | One text per request; the app embeds 8 in parallel |
| `EMBED_DIM` | `768` | Must equal the Firestore index dimension (max 2048). Changing it means a new index and re-ingesting |
| `TOP_K` | `4` | Passages sent to the model |
| `MIN_SCORE` | `0.35` (vertex) / `0.06` (hash) | Cosine similarity below this is treated as irrelevant |
| `CHUNK_CHARS` / `CHUNK_OVERLAP` | `900` / `150` | |
| `MAX_UPLOAD_MB` | `5` | |
| `ADMIN_TOKEN` | unset | If set, upload/delete/seed **and the trace dashboard** need header `X-Admin-Token` |
| `STREAM_DELAY_MS` | `25` | Offline mode only: pause between "streamed" words, so the demo looks like a real stream |
| `GEMINI_THINKING_LEVEL` | unset | e.g. `low`: less thinking, lower TTFT. Compare on the dashboard |
| `TRACE_STORE` | `firestore` with Firestore, else `memory` | Where `/dashboard` reads traces from |
| `TRACE_TTL_DAYS` | `7` | Firestore traces get `expire_at`; the TTL policy deletes them |
| `TRACE_QUESTION_CHARS` | `160` | Question text kept in traces and logs; `0` keeps none |
| `PRICE_INPUT_PER_M` / `PRICE_OUTPUT_PER_M` / `PRICE_EMBED_PER_M` | `0.30` / `2.50` / `0.15` | USD per 1M tokens for the cost estimate; check current Vertex AI prices |

## 6. API

| Method | Path | What it does |
|---|---|---|
| GET | `/` | The web UI |
| GET | `/health` | `{"status":"ok"}` |
| GET | `/api/info` | Backends, document and chunk counts |
| GET | `/api/documents` | List documents |
| POST | `/api/documents` | Upload (multipart `file`: PDF, TXT, MD) |
| DELETE | `/api/documents/{id}` | Delete a document, its chunks and its file |
| POST | `/api/seed` | Load the sample documents (skips ones already loaded) |
| POST | `/api/ask` | `{"question": "...", "top_k": 4}` → answer, sources, timings, token usage, metrics |
| POST | `/api/ask/stream` | Same body; Server-Sent Events: `start`, `sources`, `token`…, `done` (with metrics) or `error` |
| GET | `/dashboard` | The request lifecycle dashboard |
| GET | `/api/traces?since=&limit=` | Recent traces, newest first (admin token if set) |
| GET | `/api/traces/{id}` | One trace: spans, events, metrics, browser timings |
| POST | `/api/traces/{id}/client` | The browser reports its own TTFB/TTFT/E2E |

Try streaming from a terminal: `curl -N -X POST localhost:8000/api/ask/stream -H "Content-Type: application/json" -d '{"question":"What is Cloud Run?"}'`

Interactive docs: `/docs`.

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| 503 "vector index is missing or still building" | `gcloud firestore indexes composite list`; wait for READY, or re-run `setup_gcp.sh` |
| 503 "Permission … denied" from Vertex AI | The service account needs `roles/aiplatform.user`; deploy with `--service-account` (deploy.sh does) |
| 503 "Firestore refused the request (403)" | The service account needs `roles/datastore.user` |
| 404 from Vertex AI | Model ID retired or not offered in that location: change `GEMINI_MODEL` / `EMBED_LOCATION` |
| Deploy fails: "must support amd64/linux" | Build with `--platform linux/amd64`, or `USE_CLOUD_BUILD=1 bash scripts/deploy.sh 1.0` |
| Upload says "No text found" | It's a scanned PDF (images). Extract text first, or add Document AI OCR as an extension |

| Tokens arrive all at once instead of streaming | Something between the browser and the app is buffering. Test with `curl -N` against the Cloud Run URL. Don't put the app behind a proxy that buffers; keep Cloud Run's default HTTP/1 to the container |
| `/dashboard` shows only some requests | `TRACE_STORE=memory` keeps traces per instance. Use `firestore` on Cloud Run (deploy.sh does) |
| Log-based metric charts are empty | They count only log lines written after `setup_observability.sh` created them, and need a minute or two to appear |

## 8. Ideas to extend it in class

- Stream the answer token by token (`generate_content_stream` + server-sent events).
- Re-rank the top 10 chunks with Gemini before answering.
- Add OCR for scanned PDFs with Document AI, triggered by a Cloud Storage upload event.
- Keep per-user collections and filter `find_nearest` with a pre-filter (needs a composite vector index).
- Evaluate answers: a small question set with expected sources, scored on every deploy.

## Project layout

```
app/
  main.py          FastAPI routes, request logging, web UI
  rag.py           ingest and answer pipelines (timed)
  chunking.py      paragraph-aware chunks with overlap and section headings
  extract.py       PDF / TXT / MD → text
  embeddings.py    VertexEmbedder (gemini-embedding-001) | HashEmbedder (offline)
  vectorstore.py   FirestoreStore (vector search) | MemoryStore
  filestore.py     GcsFiles (Cloud Storage) | LocalFiles
  llm.py           GeminiWriter (grounded prompt, citations, streaming) | OfflineWriter
  observability.py NEW: request traces, spans, events, TTFB/TTFT/TPOT/E2E, cost, trace stores
  config.py        every setting, from environment variables
  logging_setup.py JSON logs for Cloud Logging (with Cloud Trace correlation)
static/index.html  the UI: streaming answers with live metrics (no build step, no external scripts)
static/dashboard.html  NEW: the request lifecycle dashboard
observability/     NEW: log-based metric definitions + Cloud Monitoring dashboard JSON
sample_docs/       six course notes to demo with
scripts/           env.sh, setup_gcp.sh, deploy.sh, smoke_test.sh, teardown.sh, deploy_hf.sh,
                   setup_observability.sh / .ps1 (NEW)
hf-space/README.md the Space card: sdk: docker, app_port: 8080
docs/              DEPLOY_GCP_CLI.md, DEPLOY_HF_SPACE.md, OBSERVABILITY.md (NEW)
tests/             41 offline tests, with fake Google clients for the cloud adapters
```

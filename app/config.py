"""
config.py - every setting comes from an environment variable
============================================================
Run locally with no cloud account (the defaults), or switch each part to its
Google Cloud service one variable at a time:

    Part              Offline (default)          Google Cloud
    ----------------  -------------------------  ---------------------------------
    Embeddings        EMBEDDINGS=hash            EMBEDDINGS=vertex   (gemini-embedding-001)
    Vector store      VECTOR_STORE=memory        VECTOR_STORE=firestore (vector search)
    File storage      FILE_STORE=local           FILE_STORE=gcs      (Cloud Storage bucket)
    Answer writer     LLM=offline                LLM=gemini          (Gemini on Vertex AI)

deploy.sh sets all four to their Google Cloud values.
"""

import json
import os
import tempfile


def _flag(name: str, default: str) -> str:
    return os.getenv(name, default).strip().lower()


# NEW for Hugging Face Spaces (or any host outside Google Cloud) -----------------------
# On Cloud Run the service account is attached to the service, so there is no key at all.
# Outside Google Cloud the Google libraries need a key FILE, but a Space secret arrives as
# an environment variable. If GCP_SA_KEY_JSON holds the key's JSON, write it to a private
# temp file and point Application Default Credentials (GOOGLE_APPLICATION_CREDENTIALS) at it.
def _key_from_env() -> None:
    raw = os.getenv("GCP_SA_KEY_JSON", "").strip()
    if not raw or os.getenv("GOOGLE_APPLICATION_CREDENTIALS"):
        return
    try:
        key = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("GCP_SA_KEY_JSON is set but is not valid JSON: paste the whole key file.") from exc
    fd, path = tempfile.mkstemp(prefix="gcp-key-", suffix=".json")  # mode 0600: this user only
    with os.fdopen(fd, "w") as f:
        json.dump(key, f)
    os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = path
    os.environ.setdefault("GOOGLE_CLOUD_PROJECT", key.get("project_id", ""))


_key_from_env()


APP_NAME = "AskDocs"
APP_VERSION = os.getenv("APP_VERSION", "1.0.0")
PORT = int(os.getenv("PORT", "8080"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

EMBEDDINGS = _flag("EMBEDDINGS", "hash")
VECTOR_STORE = _flag("VECTOR_STORE", "memory")
FILE_STORE = _flag("FILE_STORE", "local")
LLM = _flag("LLM", "offline")

# Google Cloud
GOOGLE_CLOUD_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "")
GEMINI_LOCATION = os.getenv("GEMINI_LOCATION", "global")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
EMBED_LOCATION = os.getenv("EMBED_LOCATION", "us-central1")
EMBED_MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-001")
EMBED_DIM = int(os.getenv("EMBED_DIM", "768"))  # must match the Firestore vector index
FIRESTORE_DATABASE = os.getenv("FIRESTORE_DATABASE", "(default)")
GCS_BUCKET = os.getenv("GCS_BUCKET", "")
LOCAL_FILES_DIR = os.getenv("LOCAL_FILES_DIR", "/tmp/askdocs-files")

# RAG behaviour
CHUNK_CHARS = int(os.getenv("CHUNK_CHARS", "900"))
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "150"))
TOP_K = int(os.getenv("TOP_K", "4"))
# Cosine similarity below this = "not relevant". Scales differ by embedder: word-hash
# vectors of long chunks score low even when relevant; Gemini embeddings score higher.
MIN_SCORE = float(os.getenv("MIN_SCORE", "0.35" if EMBEDDINGS == "vertex" else "0.06"))
MAX_UPLOAD_MB = float(os.getenv("MAX_UPLOAD_MB", "5"))

# Optional: protect upload / delete / seed with a shared token (header X-Admin-Token)
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")

# Load the bundled course notes at start-up when the store is empty (offline mode only;
# on Google Cloud, press "Load sample documents" in the UI or call POST /api/seed)
SEED_ON_START = _flag("SEED_ON_START", "true" if VECTOR_STORE == "memory" else "false") == "true"


# ----------------------------------------------------------------------------- streaming
# NEW: answers are streamed token by token over Server-Sent Events (SSE).
# Offline mode has no model, so the extractive writer "streams" its answer word by word
# with this pause between words. It only exists so the UI behaves the same offline; set it
# to 0 to turn the pacing off. Gemini's real stream ignores it.
STREAM_DELAY_MS = float(os.getenv("STREAM_DELAY_MS", "25"))

# Gemini 3.x models "think" before the first output token. Thinking improves answers but
# adds to time-to-first-token (TTFT). Leave empty for the model's default, or try "low"
# and watch TTFT drop on the dashboard. (Check the model's docs for the levels it accepts.)
GEMINI_THINKING_LEVEL = os.getenv("GEMINI_THINKING_LEVEL", "").strip().lower()

# ----------------------------------------------------------------------------- observability
# NEW: every "work" request (ask, ask/stream, upload, delete, seed) produces one TRACE:
# its spans (embed, search, prefill, decode...), events (first byte, first token...) and
# derived metrics (TTFB, TTFT, TPOT, E2E...). See app/observability.py.
#
# Where traces are kept, for the /dashboard page:
#   memory     a ring buffer inside this instance (free; lost on restart; one instance only)
#   firestore  the "traces" collection, shared by all instances. One small write per
#              request, and the dashboard reads only NEW traces each time it refreshes,
#              so a demo stays far inside Firestore's free daily quota. A TTL policy
#              (scripts/setup_observability.sh) deletes traces after TRACE_TTL_DAYS.
# Every trace is ALSO written to stdout as one JSON line, which Cloud Run sends to Cloud
# Logging for free (within the monthly allotment): that is the long-term record.
TRACE_STORE = _flag("TRACE_STORE", "firestore" if VECTOR_STORE == "firestore" else "memory")
TRACE_KEEP = int(os.getenv("TRACE_KEEP", "500"))           # memory store: newest N traces
TRACE_TTL_DAYS = int(os.getenv("TRACE_TTL_DAYS", "7"))     # firestore store: expire_at = now + N days
# Questions can contain personal data. Keep the first N characters in traces and logs, or
# set 0 to record no question text at all (the metrics still work).
TRACE_QUESTION_CHARS = int(os.getenv("TRACE_QUESTION_CHARS", "160"))

# Cost estimate shown per request, in US dollars per 1 million tokens. These are list
# prices noted in Dec 2026 for gemini-3.5-flash-lite and gemini-embedding-001 on Vertex AI;
# they change, so check the Vertex AI pricing page and override with env vars. Thinking
# tokens are billed as output tokens. Offline mode costs nothing.
PRICE_INPUT_PER_M = float(os.getenv("PRICE_INPUT_PER_M", "0.30"))
PRICE_OUTPUT_PER_M = float(os.getenv("PRICE_OUTPUT_PER_M", "2.50"))
PRICE_EMBED_PER_M = float(os.getenv("PRICE_EMBED_PER_M", "0.15"))

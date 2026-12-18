#!/usr/bin/env bash
# AskDocs - check the live service end to end
# ===========================================
# Health -> backends -> load the sample documents -> ask a question -> show the answer.
# If you deployed with ADMIN_TOKEN, export the same ADMIN_TOKEN before running this.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')
AUTH=(); [[ -n "${ADMIN_TOKEN:-}" ]] && AUTH=(-H "X-Admin-Token: ${ADMIN_TOKEN}")

echo "GET  /health";   curl -fsS "$URL/health"; echo
echo "GET  /api/info"; curl -fsS "$URL/api/info"; echo
echo "POST /api/seed   (embeds six course notes with Vertex AI; ~30 s the first time)"
curl -fsS -X POST ${AUTH[@]+"${AUTH[@]}"} "$URL/api/seed"; echo
echo "POST /api/ask"
curl -fsS -X POST "$URL/api/ask" -H "Content-Type: application/json" \
  -d '{"question": "How does Cloud Run call Gemini without an API key?"}' \
  | python3 -c 'import json,sys; r=json.load(sys.stdin); print("\nANSWER:", r["answer"]); print("SOURCES:", [(s["n"], s["doc_name"], s["score"]) for s in r["sources"]]); print("TIMINGS (ms):", r["timings_ms"]); print("TOKENS:", r["usage"])'
echo
echo "POST /api/ask/stream   (NEW: raw Server-Sent Events; -N turns off curl's buffering so you see tokens arrive)"
curl -sN -X POST "$URL/api/ask/stream" -H "Content-Type: application/json" \
  -d '{"question": "How do I roll back a bad Cloud Run release?"}' | grep -E '^(event|data): ' | grep -v '"sources"' | head -40
echo "..."
echo
echo "Open the app:       $URL"
echo "Request dashboard:  $URL/dashboard"

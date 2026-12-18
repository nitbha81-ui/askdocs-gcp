#!/usr/bin/env bash
# AskDocs - build, push and deploy to Cloud Run
# =============================================
# Run from the project folder:   bash scripts/deploy.sh 1.0
#   (the argument is the image version; use a new one for every release)
#
# Optional, before running:
#   export ADMIN_TOKEN=$(openssl rand -hex 12)   # only you can upload/delete; anyone can ask
#   export USE_CLOUD_BUILD=1                     # build on Google's machines (no local Docker)
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh

VERSION="${1:-1.0}"
IMAGE="${IMAGE_BASE}:${VERSION}"

if [[ "${USE_CLOUD_BUILD:-0}" == "1" ]]; then
  echo "==> Building $IMAGE with Cloud Build"
  gcloud builds submit --tag "$IMAGE" .
else
  echo "==> Building $IMAGE locally (linux/amd64 for Cloud Run)"
  docker build --platform linux/amd64 -t "$IMAGE" .
  echo "==> Pushing to Artifact Registry"
  docker push "$IMAGE"
fi

ENV_VARS="APP_VERSION=${VERSION}"
ENV_VARS+=",EMBEDDINGS=vertex,VECTOR_STORE=firestore,FILE_STORE=gcs,LLM=gemini"
ENV_VARS+=",GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GCS_BUCKET=${BUCKET}"
ENV_VARS+=",GEMINI_MODEL=gemini-3.5-flash-lite,GEMINI_LOCATION=global"
ENV_VARS+=",EMBED_MODEL=gemini-embedding-001,EMBED_LOCATION=us-central1,EMBED_DIM=${EMBED_DIM}"
# NEW: observability. Traces for /dashboard go to Firestore (shared by every instance) and expire
# after 7 days (TTL policy from scripts/setup_observability.sh). Every trace is also one JSON log line.
ENV_VARS+=",TRACE_STORE=firestore,TRACE_TTL_DAYS=7,TRACE_QUESTION_CHARS=160"
# Optional: export GEMINI_THINKING_LEVEL=low before deploying to trade a little quality for lower TTFT.
if [[ -n "${GEMINI_THINKING_LEVEL:-}" ]]; then ENV_VARS+=",GEMINI_THINKING_LEVEL=${GEMINI_THINKING_LEVEL}"; fi
if [[ -n "${ADMIN_TOKEN:-}" ]]; then
  ENV_VARS+=",ADMIN_TOKEN=${ADMIN_TOKEN}"
  echo "==> Uploads and deletes will need the admin token you exported."
fi

echo "==> Deploying $SERVICE"
gcloud run deploy "$SERVICE" \
  --image "$IMAGE" \
  --region "$REGION" \
  --service-account "$SA_EMAIL" \
  --allow-unauthenticated \
  --memory 1Gi \
  --cpu 1 \
  --concurrency 40 \
  --min-instances 0 \
  --max-instances 3 \
  --timeout 120 \
  --set-env-vars "$ENV_VARS"

URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')
echo
echo "AskDocs is live:  $URL"
echo "API docs:         $URL/docs"
echo "Dashboard:        $URL/dashboard"
echo "Next:             bash scripts/smoke_test.sh   (loads the sample documents and streams an answer)"
echo "Once:             bash scripts/setup_observability.sh   (TTL policy, log-based metrics, Monitoring dashboard)"

#!/usr/bin/env bash
# AskDocs - deploy the same Docker image to a Hugging Face Docker Space
# ======================================================================
# Run from the project folder:
#
#   bash scripts/deploy_hf.sh <hf-username>/askdocs            # offline mode: no keys, no cost
#   bash scripts/deploy_hf.sh <hf-username>/askdocs gcp        # use Vertex AI, Firestore, Cloud Storage
#
# Prerequisites
#   pip install -U huggingface_hub     (gives the `hf` command)
#   hf auth login                      (a token with WRITE access)
#   A PRO account: creating a Docker Space needs a paid plan (Gradio on ZeroGPU and static Spaces don't).
#
# gcp mode also needs
#   scripts/env.sh filled in and scripts/setup_gcp.sh already run (Firestore index, bucket, service account)
#   export GCP_SA_KEY_JSON="$(cat askdocs-key.json)"    (see docs/DEPLOY_HF_SPACE.md, step B2)
#
# Optional: export ADMIN_TOKEN=$(openssl rand -hex 12)   only you can upload/delete; anyone can ask
set -euo pipefail
cd "$(dirname "$0")/.."

SPACE_ID="${1:?Usage: bash scripts/deploy_hf.sh <hf-username>/askdocs [offline|gcp]}"
MODE="${2:-offline}"

command -v hf >/dev/null || { echo "Install the Hugging Face CLI: pip install -U huggingface_hub" >&2; exit 1; }
hf auth whoami >/dev/null 2>&1 || { echo "Log in first: hf auth login" >&2; exit 1; }

echo "==> Creating the Space $SPACE_ID (Docker SDK; skipped if it exists)"
hf repos create "$SPACE_ID" --type space --sdk docker --exist-ok

if [[ "$MODE" == "gcp" ]]; then
  source scripts/env.sh
  [[ "$PROJECT_ID" != "your-project-id" ]] || { echo "Edit scripts/env.sh first: set PROJECT_ID." >&2; exit 1; }
  [[ -n "${GCP_SA_KEY_JSON:-}" ]] || { echo "export GCP_SA_KEY_JSON=\"\$(cat askdocs-key.json)\" first." >&2; exit 1; }
  echo "==> Variables: Google Cloud backends"
  hf spaces variables add "$SPACE_ID" \
    -e EMBEDDINGS=vertex -e VECTOR_STORE=firestore -e FILE_STORE=gcs -e LLM=gemini \
    -e GOOGLE_CLOUD_PROJECT="$PROJECT_ID" -e GCS_BUCKET="$BUCKET" \
    -e GEMINI_MODEL=gemini-3.5-flash-lite -e GEMINI_LOCATION=global \
    -e EMBED_MODEL=gemini-embedding-001 -e EMBED_LOCATION=us-central1 -e EMBED_DIM="$EMBED_DIM"
  echo "==> Secret: the service account key (read from your environment, not typed on the command line)"
  hf spaces secrets add "$SPACE_ID" -s GCP_SA_KEY_JSON
elif [[ "$MODE" != "offline" ]]; then
  echo "Mode must be 'offline' or 'gcp', not '$MODE'." >&2; exit 1
fi

if [[ -n "${ADMIN_TOKEN:-}" ]]; then
  echo "==> Secret: ADMIN_TOKEN (uploads and deletes will need it)"
  hf spaces secrets add "$SPACE_ID" -s ADMIN_TOKEN
fi

# Upload only what the image needs, plus the Space README (its YAML header says sdk: docker, app_port: 8080)
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
cp -r Dockerfile .dockerignore requirements.txt app static sample_docs "$STAGE"/
cp hf-space/README.md "$STAGE/README.md"
find "$STAGE" -name __pycache__ -type d -prune -exec rm -rf {} +

echo "==> Uploading (this commit triggers the Docker build on Hugging Face)"
hf upload "$SPACE_ID" "$STAGE" . --type space --commit-message "Deploy AskDocs ($MODE mode)"

echo "==> Waiting for the build and start (a few minutes the first time)"
if hf spaces wait "$SPACE_ID" --timeout 15m; then
  HOST=$(python3 -c 'import sys; from huggingface_hub import HfApi; print(HfApi().space_info(sys.argv[1]).host or "")' "$SPACE_ID" 2>/dev/null || true)
  echo
  echo "AskDocs is live:  https://huggingface.co/spaces/$SPACE_ID"
  if [[ -n "$HOST" ]]; then echo "Direct app URL:   $HOST   (API docs: $HOST/docs)"; fi
else
  echo "The Space did not reach RUNNING. Build logs:  hf spaces logs $SPACE_ID --build" >&2
  echo "Run logs:  hf spaces logs $SPACE_ID" >&2
  exit 1
fi

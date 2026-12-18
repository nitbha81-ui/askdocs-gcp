#!/usr/bin/env bash
# AskDocs - one-time Google Cloud setup (safe to run again: it skips what exists)
# ==============================================================================
# Prerequisites: gcloud installed, `gcloud auth login` done, billing enabled on the
# project, and PROJECT_ID set in scripts/env.sh. Run from the project folder:
#
#     bash scripts/setup_gcp.sh
#
# Creates:
#   APIs            Cloud Run, Artifact Registry, Cloud Build, Vertex AI, Firestore, Storage
#   Firestore       the (default) database, in Native mode, in $REGION
#   Vector index    on chunks.embedding, 768 dimensions, so find_nearest works
#   Bucket          gs://$BUCKET for the uploaded files
#   Service account $SA_NAME with only three permissions:
#                     roles/aiplatform.user   call Gemini and the embedding model
#                     roles/datastore.user    read and write Firestore
#                     roles/storage.objectAdmin  on the one bucket only
#   Registry        the Docker repository $REPO (shared with the course projects)
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh

if [[ "$PROJECT_ID" == "your-project-id" ]]; then
  echo "Edit scripts/env.sh first: set PROJECT_ID to your project ID (gcloud projects list)." >&2
  exit 1
fi

echo "==> Project and region"
gcloud config set project "$PROJECT_ID"
gcloud config set run/region "$REGION"

echo "==> Enabling APIs (takes a minute the first time)"
gcloud services enable \
  run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  aiplatform.googleapis.com firestore.googleapis.com storage.googleapis.com

echo "==> Artifact Registry repository: $REPO"
gcloud artifacts repositories describe "$REPO" --location "$REGION" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "$REPO" --repository-format=docker --location="$REGION" \
    --description="Images for the GenAI course"
gcloud auth configure-docker "${REGION}-docker.pkg.dev" --quiet

echo "==> Firestore database (Native mode) in $REGION"
gcloud firestore databases describe --database="(default)" >/dev/null 2>&1 || \
  gcloud firestore databases create --database="(default)" --location="$REGION" --type=firestore-native

echo "==> Firestore vector index on chunks.embedding (${EMBED_DIM} dims)"
if gcloud firestore indexes composite list --database="(default)" --format="value(name)" 2>/dev/null | grep -q .; then
  echo "    An index already exists; check: gcloud firestore indexes composite list"
else
  gcloud firestore indexes composite create \
    --collection-group=chunks \
    --query-scope=COLLECTION \
    --field-config="field-path=embedding,vector-config={dimension=${EMBED_DIM},flat={}}" \
    --database="(default)"
fi
echo "    The index takes a few minutes to build. Status: gcloud firestore indexes composite list"

echo "==> Cloud Storage bucket gs://$BUCKET"
gcloud storage buckets describe "gs://$BUCKET" >/dev/null 2>&1 || \
  gcloud storage buckets create "gs://$BUCKET" --location="$REGION" \
    --uniform-bucket-level-access --public-access-prevention

echo "==> Service account $SA_EMAIL and its three roles"
gcloud iam service-accounts describe "$SA_EMAIL" >/dev/null 2>&1 || \
  gcloud iam service-accounts create "$SA_NAME" --display-name "AskDocs on Cloud Run"
for role in roles/aiplatform.user roles/datastore.user; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member "serviceAccount:${SA_EMAIL}" --role "$role" --condition None --quiet >/dev/null
done
gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member "serviceAccount:${SA_EMAIL}" --role roles/storage.objectAdmin >/dev/null

echo
echo "Setup done. Next: bash scripts/deploy.sh 1.0"

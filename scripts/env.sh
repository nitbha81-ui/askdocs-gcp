# AskDocs - names used by every script. Edit PROJECT_ID, then:  source scripts/env.sh

export PROJECT_ID="your-project-id"        # gcloud projects list -> PROJECT_ID column
export REGION="asia-south1"                # Mumbai: Cloud Run, Firestore and the bucket live here
export SERVICE="askdocs"
export REPO="genai-repo"                   # Artifact Registry repository (shared with the course)
export BUCKET="${PROJECT_ID}-askdocs"      # Cloud Storage bucket for uploaded files
export SA_NAME="askdocs-sa"
export SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
export EMBED_DIM="768"                     # must match the Firestore vector index
export IMAGE_BASE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO}/${SERVICE}"

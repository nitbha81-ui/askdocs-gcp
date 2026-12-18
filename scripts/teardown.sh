#!/usr/bin/env bash
# AskDocs - delete what the demo created, so nothing keeps billing
# ================================================================
# Each command asks for confirmation. The Firestore database is kept (the free tier
# covers it); delete its data with the console or: gcloud firestore databases delete
cd "$(dirname "$0")/.."
source scripts/env.sh

gcloud run services delete "$SERVICE" --region "$REGION"
gcloud storage rm --recursive "gs://$BUCKET"
gcloud iam service-accounts delete "$SA_EMAIL"
gcloud artifacts docker images delete "${IMAGE_BASE}" --delete-tags
echo "Firestore data: Console -> Firestore -> collections 'documents' and 'chunks' -> delete,"
echo "or remove the whole project: gcloud projects delete $PROJECT_ID"

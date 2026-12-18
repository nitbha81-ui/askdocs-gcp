---
title: AskDocs
emoji: 📚
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 8080
short_description: RAG over your documents, with citations
---

# AskDocs on Hugging Face Spaces

Upload PDFs or notes, ask questions, and get answers only from your documents, with numbered citations.

This Space runs the same Docker image as the Google Cloud Run version.

- **Offline mode (default):** word-hash retrieval, in-memory vectors and an extractive answer writer. No keys, no cost. Uploads live in `/tmp` and disappear when the Space restarts.
- **Google Cloud mode:** set the variables `EMBEDDINGS=vertex`, `VECTOR_STORE=firestore`, `FILE_STORE=gcs`, `LLM=gemini`, `GCS_BUCKET`, and the secret `GCP_SA_KEY_JSON` (a service account key). The Space then uses Vertex AI, Firestore and Cloud Storage exactly like Cloud Run.

`app_port: 8080` tells Spaces which port the container listens on (the Dockerfile's default), so the Dockerfile needs no change.

Created by Vijay Kishor Singh.

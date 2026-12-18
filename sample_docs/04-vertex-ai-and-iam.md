# Vertex AI, service accounts and IAM


## Vertex AI

Vertex AI is Google Cloud's platform for machine learning and generative AI. It serves Gemini models, partner models such as Claude through Model Garden, open models, and embedding models such as gemini-embedding-001. Usage is billed to your Google Cloud project, per token for generative models.

Model versions retire on a schedule, and requests to a retired model ID fail. Keep the model ID in a setting such as the GEMINI_MODEL environment variable, so switching models is gcloud run services update SERVICE --update-env-vars GEMINI_MODEL=new-id, not a code change.

## No API keys: identity instead

On Vertex AI, access comes from who the code runs as. On a laptop, gcloud auth application-default login stores Application Default Credentials (ADC) that client libraries such as google-genai find automatically. On Cloud Run, the service runs as a service account and the libraries fetch short-lived tokens for it. Nothing secret is stored in code, images or environment variables.

## Service accounts and least privilege

A service account is an identity for software. Create one per service:

gcloud iam service-accounts create summarizer-sa

Grant only the roles the service needs. To call Gemini and embedding models: roles/aiplatform.user. To read and write Firestore: roles/datastore.user. To read and write objects in one bucket, grant roles/storage.objectAdmin on that bucket only. Deploy with --service-account summarizer-sa@PROJECT_ID.iam.gserviceaccount.com.

Avoid the default compute service account: it often has the broad Editor role on the whole project.

## Typical errors

An HTTP 403 "Permission aiplatform.endpoints.predict denied" means the identity making the call lacks roles/aiplatform.user. A 403 saying the Vertex AI API has not been used in the project means aiplatform.googleapis.com is not enabled. A 404 usually means a misspelt or retired model ID, or a model that is not offered in the chosen location. A 429 means a quota was exceeded: cap Cloud Run's max instances, retry with exponential backoff, or request more quota.

## RAG on Google Cloud

A retrieval-augmented generation (RAG) app answers from your own documents. Ingest: extract text, split it into chunks, embed each chunk with an embedding model, and store the vectors. Answer: embed the question, find the nearest chunks with vector search, put them into the prompt as numbered sources, and ask the model to answer only from them with citations. On Google Cloud the pieces map to Cloud Storage for files, Vertex AI embeddings, Firestore vector search or Vertex AI Vector Search for retrieval, Gemini for the answer, and Cloud Run to serve it.

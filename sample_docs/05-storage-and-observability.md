# Data and observability on Google Cloud


## Firestore or Cloud Storage?

Firestore is a serverless document database: JSON-like documents grouped in collections. Use it for records you query by field, such as chat history or summaries. Every Cloud Run instance sees the same data, and it survives deploys and scale to zero. Create the default database once with gcloud firestore databases create --location=asia-south1; the location can't be changed later.

Firestore also supports vector search: store an embedding in a Vector field, create a vector index with the same dimension (up to 2048), and query with find_nearest using cosine, Euclidean or dot-product distance.

Cloud Storage is object storage for files of any size, kept in buckets: uploaded PDFs, exports, images and model weights. Bucket names are global, so prefix them with the project ID. Create one with gcloud storage buckets create gs://PROJECT_ID-files --location=asia-south1 --uniform-bucket-level-access.

Rule of thumb: rows you query go in Firestore; files you store and fetch whole go in Cloud Storage. Many GenAI apps use both.

## Cloud Logging

Everything a Cloud Run container prints to stdout or stderr goes to Cloud Logging. If each line is JSON, the key "severity" becomes the log level, "message" becomes the summary, and every other key becomes a searchable field under jsonPayload.

Read recent logs: gcloud run services logs read SERVICE --region REGION --limit 20.
Only errors: gcloud logging read "resource.type=cloud_run_revision AND severity>=ERROR" --limit 10.
Slow requests: gcloud logging read "jsonPayload.latency_ms>500" --limit 10.

## Cloud Monitoring

Cloud Run records request count, latency percentiles, instance count, CPU and memory use without any code. A log-based metric turns matching log lines into a chartable metric: gcloud logging metrics create NAME --log-filter "...". An uptime check calls a URL such as /health every few minutes from several regions, and an alerting policy emails you when it fails.

## What to watch for an LLM app

Request rate, error rate, p95 latency, instance count, model latency and errors, input and output tokens per request, and cost. Log token counts with every answer so cost per request can be charted.

# Deploy AskDocs to Google Cloud Run, step by step (gcloud CLI)

Every command the scripts run, one at a time, with what it does and how to check it worked. The scripts (`setup_gcp.sh`, `deploy.sh`) do exactly this; type it by hand once so you know what they hide.

Created by Vijay Kishor Singh.

```
 your laptop / Cloud Shell                         Google Cloud (asia-south1)
 ─────────────────────────                         ─────────────────────────────────────────────
 docker build ──push──▶ Artifact Registry ──image──▶ Cloud Run "askdocs"  (runs as askdocs-sa)
                                                       │  ├─▶ Vertex AI   embeddings + Gemini
                                                       │  ├─▶ Firestore   chunks + vector index
                                                       │  └─▶ Cloud Storage  original files
                                                       └─▶ Cloud Logging  JSON logs
```

## Step 0. Choose where to type

| Option | What you need | Good for |
|---|---|---|
| **Cloud Shell** (console → `>_` icon) | Nothing: gcloud and Docker are pre-installed | Class demos; no install problems |
| **Your laptop** | gcloud CLI, Docker Desktop, Git Bash on Windows | Building and testing the image locally first |

All commands below are bash (Cloud Shell, Git Bash, WSL, macOS, Linux). **Windows PowerShell users:** the interactive playground page has a PowerShell version of every step (switch "Shell" to PowerShell), and `scripts/env.ps1` replaces `scripts/env.sh`: load it with `. .\scripts\env.ps1` from the `askdocs-gcp` folder.

**Where the files are:** extract `askdocs-gcp.zip`. `env.sh` and `env.ps1` are in `askdocs-gcp/scripts/`. Run every command from inside the `askdocs-gcp` folder (the one with the `Dockerfile`), and set `PROJECT_ID` in the env file first.

## Step 1. Log in

```bash
gcloud auth login                 # opens a browser; this is YOUR identity, for running gcloud
gcloud --version                  # check the install
```

✅ Check: `gcloud auth list` shows your account with a `*`.

> `gcloud auth application-default login` is a different login: it's for *code* running on your laptop to call Google APIs. You only need it to run the app locally against Firestore and Vertex AI. Cloud Run doesn't use it.

## Step 2. Pick the project and set the names

```bash
gcloud projects list                                   # PROJECT_ID column
nano scripts/env.sh                                    # set PROJECT_ID="your-project-id"
source scripts/env.sh                                  # exports PROJECT_ID, REGION, BUCKET, SA_EMAIL, IMAGE_BASE…
gcloud config set project "$PROJECT_ID"
gcloud config set run/region "$REGION"                 # asia-south1 (Mumbai)
gcloud billing projects describe "$PROJECT_ID" --format="value(billingEnabled)"
```

✅ Check: the last command prints `True`. If it prints `False`, link a billing account (the free trial works) in Console → Billing.

`env.sh` is the single place for names. Every later command uses these variables, so if you open a new terminal, run `source scripts/env.sh` again.

## Step 3. Turn on the APIs

```bash
gcloud services enable \
  run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  aiplatform.googleapis.com firestore.googleapis.com storage.googleapis.com
```

| API | Why AskDocs needs it |
|---|---|
| `run` | runs the container |
| `artifactregistry` | stores the Docker image |
| `cloudbuild` | only if you build on Google's machines (Step 8, option B) |
| `aiplatform` | Vertex AI: `gemini-embedding-001` and Gemini |
| `firestore` | chunks, vectors and vector search |
| `storage` | the bucket with uploaded files |

✅ Check: `gcloud services list --enabled | grep -E "run|aiplatform|firestore"`

## Step 4. Create the image repository (Artifact Registry)

```bash
gcloud artifacts repositories create "$REPO" \
  --repository-format=docker --location="$REGION" \
  --description="Images for the GenAI course"

gcloud auth configure-docker "${REGION}-docker.pkg.dev" --quiet
```

The second command lets your local `docker push` log in to `asia-south1-docker.pkg.dev` with your gcloud identity.

✅ Check: `gcloud artifacts repositories list --location "$REGION"` shows `genai-repo`. (If it already exists from an earlier session, the create command fails with "already exists"; that's fine.)

## Step 5. Create Firestore and the vector index

```bash
gcloud firestore databases create --database="(default)" \
  --location="$REGION" --type=firestore-native

gcloud firestore indexes composite create \
  --collection-group=chunks \
  --query-scope=COLLECTION \
  --field-config="field-path=embedding,vector-config={dimension=768,flat={}}" \
  --database="(default)"
```

- Keep the quotes around `"(default)"`: bash and PowerShell both treat bare parentheses as syntax.
- Write `vector-config` without JSON quotes, as above. The JSON form (`'{"dimension":"768",...}'`) works in bash but fails on Windows, where PowerShell strips the inner double quotes before gcloud sees them.
- The index tells Firestore that `chunks.embedding` is a 768-number vector, so `find_nearest` can search it. `768` must equal `EMBED_DIM` in the app.
- Firestore's location is permanent for that database. Choose it once.

✅ Check (repeat until `READY`, 2 to 5 minutes the first time):

```bash
gcloud firestore indexes composite list --database="(default)"
```

## Step 6. Create the bucket for uploaded files

```bash
gcloud storage buckets create "gs://$BUCKET" --location="$REGION" \
  --uniform-bucket-level-access --public-access-prevention
```

`--public-access-prevention` means no file in it can ever be made public by mistake.

✅ Check: `gcloud storage buckets describe "gs://$BUCKET" --format="value(location)"` prints `ASIA-SOUTH1`.

## Step 7. Create the app's identity: a service account with three roles

```bash
gcloud iam service-accounts create "$SA_NAME" --display-name "AskDocs on Cloud Run"

gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member "serviceAccount:${SA_EMAIL}" --role roles/aiplatform.user --condition None
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member "serviceAccount:${SA_EMAIL}" --role roles/datastore.user --condition None
gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member "serviceAccount:${SA_EMAIL}" --role roles/storage.objectAdmin
```

| Role | Granted on | Lets the app |
|---|---|---|
| `roles/aiplatform.user` | project | call the embedding model and Gemini |
| `roles/datastore.user` | project | read and write Firestore |
| `roles/storage.objectAdmin` | **this bucket only** | save and delete uploaded files |

This is why there is **no API key anywhere**: Cloud Run gives the container short-lived tokens for this service account automatically.

✅ Check: `gcloud projects get-iam-policy "$PROJECT_ID" --flatten="bindings[].members" --filter="bindings.members:$SA_EMAIL" --format="value(bindings.role)"` prints the two project roles.

## Step 8. Build and push the image

**Option A: build on your laptop** (needs Docker Desktop running)

```bash
export VERSION=1.0
docker build --platform linux/amd64 -t "$IMAGE_BASE:$VERSION" .
docker run --rm -p 8080:8080 "$IMAGE_BASE:$VERSION"      # optional: test offline at http://localhost:8080, Ctrl+C to stop
docker push "$IMAGE_BASE:$VERSION"
```

`--platform linux/amd64` matters on Apple silicon Macs: Cloud Run runs x86-64 machines.

**Option B: build on Google's machines** (no local Docker; good in Cloud Shell or on slow Wi-Fi)

```bash
export VERSION=1.0
gcloud builds submit --tag "$IMAGE_BASE:$VERSION" .
```

`.gcloudignore` decides what gets uploaded for the build (no `.venv`, no `.env`, no key files).

✅ Check: `gcloud artifacts docker images list "$IMAGE_BASE"` shows the tag.

## Step 9. Deploy to Cloud Run

```bash
gcloud run deploy "$SERVICE" \
  --image "$IMAGE_BASE:$VERSION" \
  --region "$REGION" \
  --service-account "$SA_EMAIL" \
  --allow-unauthenticated \
  --memory 1Gi --cpu 1 \
  --concurrency 40 --min-instances 0 --max-instances 3 --timeout 120 \
  --set-env-vars "APP_VERSION=$VERSION,EMBEDDINGS=vertex,VECTOR_STORE=firestore,FILE_STORE=gcs,LLM=gemini,GOOGLE_CLOUD_PROJECT=$PROJECT_ID,GCS_BUCKET=$BUCKET,GEMINI_MODEL=gemini-3.5-flash-lite,GEMINI_LOCATION=global,EMBED_MODEL=gemini-embedding-001,EMBED_LOCATION=us-central1,EMBED_DIM=768,TRACE_STORE=firestore,TRACE_TTL_DAYS=7,TRACE_QUESTION_CHARS=160"
```

| Flag | Meaning |
|---|---|
| `--service-account` | the container runs as `askdocs-sa`, with only its three roles |
| `--allow-unauthenticated` | anyone with the URL can open it (a public demo) |
| `--min-instances 0` | scales to zero when idle: no cost, but the first request after a pause is slower (cold start) |
| `--max-instances 3` | a ceiling on cost if the URL leaks |
| `--concurrency 40` | requests one container handles at once |
| `--set-env-vars` | flips the four backends from offline to Google Cloud (see `app/config.py`) |

✅ Check: the command ends with `Service URL: https://askdocs-…run.app`. Save it:

```bash
URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)'); echo "$URL"
```

> Shortcut for later: `gcloud run deploy askdocs --source .` builds and deploys in one command (it uses Cloud Build and this Dockerfile). It's handy, but the step-by-step version above shows students where the image lives.

## Step 10. Test it end to end

```bash
curl -s "$URL/health"                     # {"status":"ok"}
curl -s "$URL/api/info"                   # backends: gemini-embedding-001, Firestore, Cloud Storage, gemini-3.5-flash-lite
curl -s -X POST "$URL/api/seed"           # embeds the six sample docs (~30 s the first time)
curl -s -X POST "$URL/api/ask" -H "Content-Type: application/json" \
  -d '{"question":"How does Cloud Run call Gemini without an API key?"}'
```

Or simply: `bash scripts/smoke_test.sh`. Then open `$URL` in the browser.

## Step 11. Look behind the scenes

```bash
gcloud run revisions list --service "$SERVICE" --region "$REGION"
gcloud logging read 'resource.type="cloud_run_revision" AND jsonPayload.event="answer"' --limit 3 --format json
gcloud storage ls "gs://$BUCKET/uploads/"
```

Console → Firestore → `chunks`: each chunk has `text` and an `embedding` vector.

## Step 12. Ship a new version, then roll back

```bash
export VERSION=1.1
docker build --platform linux/amd64 -t "$IMAGE_BASE:$VERSION" . && docker push "$IMAGE_BASE:$VERSION"
gcloud run deploy "$SERVICE" --image "$IMAGE_BASE:$VERSION" --region "$REGION"    # other settings are kept

# A config-only change makes a new revision too, no rebuild:
gcloud run services update "$SERVICE" --region "$REGION" --update-env-vars TOP_K=6

# Roll back: send all traffic to an earlier revision (names from `revisions list`)
gcloud run services update-traffic "$SERVICE" --region "$REGION" --to-revisions askdocs-00001-abc=100
```

## Step 13. Clean up after class

```bash
bash scripts/teardown.sh        # deletes the service, bucket contents, service account and images (asks each time)
```

Set a budget alert in Console → Billing → Budgets & alerts before class, too.

## Troubleshooting

| You see | Cause and fix |
|---|---|
| `PERMISSION_DENIED … billing` | Billing not linked to the project (Step 2) |
| `denied: Permission "artifactregistry.repositories.uploadArtifacts"` on push | Run `gcloud auth configure-docker asia-south1-docker.pkg.dev` (Step 4) |
| Deploy fails: "must support amd64/linux" | Rebuild with `--platform linux/amd64`, or use Cloud Build (Step 8B) |
| 503 "vector index is missing or still building" | Wait for `READY` (Step 5) |
| 503 "Permission … denied" from Vertex AI | Missing `roles/aiplatform.user`, or deployed without `--service-account` |
| 404 from Vertex AI | Model ID retired or not offered there: `gcloud run services update askdocs --update-env-vars GEMINI_MODEL=…` |
| Container failed to start and listen on PORT | Check logs: `gcloud run services logs read askdocs --region asia-south1 --limit 50` |

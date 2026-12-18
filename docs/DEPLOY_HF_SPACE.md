# Deploy the same AskDocs code to a Hugging Face Docker Space

Same Dockerfile, same image, a different host. Part A runs the Space in offline mode (no keys, no Google account). Part B points the Space at the Vertex AI, Firestore and Cloud Storage you set up for Cloud Run.

Created by Vijay Kishor Singh.

## What changes between Cloud Run and a Docker Space

| | Cloud Run | Hugging Face Docker Space |
|---|---|---|
| Where the image is built | your laptop or Cloud Build, then pushed to Artifact Registry | Hugging Face builds it from the files you push to the Space repo |
| How you ship | `gcloud run deploy --image …` | `git push` or `hf upload` (every commit rebuilds) |
| Port | Cloud Run sets `PORT` (8080) | `app_port:` in the README's YAML header (default 7860; we set 8080) |
| User inside the container | any | user ID 1000 (our Dockerfile already uses UID 1000) |
| Settings | `--set-env-vars` | Space **Variables** (plain) and **Secrets** (hidden), both arrive as environment variables at runtime |
| Google credentials | the attached service account, no key | a service account **key** stored as a Space secret (Part B) |
| Disk | ephemeral | ephemeral: uploads are lost when the Space restarts |
| Cost | pay per use; free tier | Creating a Docker Space needs a paid plan (PRO for personal accounts); CPU Basic hardware itself has no hourly cost |

The only new file is `hf-space/README.md`, whose header tells Spaces how to run the container:

```yaml
---
title: AskDocs
emoji: 📚
sdk: docker
app_port: 8080
---
```

---

## Part A. Offline mode (no keys)

### A1. Install the CLI and log in

```bash
pip install -U huggingface_hub        # gives the `hf` command
hf auth login                         # paste a token with WRITE access from huggingface.co/settings/tokens
hf auth whoami                        # prints your username
```

### A2. Test the container locally first

The Space will run this exact image, so catch problems on your laptop where a rebuild takes seconds:

```bash
docker build -t askdocs:hf .
docker run --rm -p 8080:8080 askdocs:hf          # http://localhost:8080  (Ctrl+C to stop)
```

✅ Check: the page loads, the six sample docs are listed, and "How do I roll back a bad Cloud Run release?" returns an answer with citations.

### A3. Create the Space

```bash
export HF_USER=your-hf-username                   # the name `hf auth whoami` printed
hf repos create "$HF_USER/askdocs" --type space --sdk docker
```

(Web alternative: huggingface.co → New Space → SDK **Docker** → Blank → hardware **CPU Basic**.)

A Space is a git repo. Right now it holds only a default README.

### A4. Push the code

**Option 1: `hf upload`** (no git needed). Upload only what the image needs, plus the Space README:

```bash
STAGE=$(mktemp -d)
cp -r Dockerfile .dockerignore requirements.txt app static sample_docs "$STAGE"/
cp hf-space/README.md "$STAGE/README.md"
hf upload "$HF_USER/askdocs" "$STAGE" . --type space --commit-message "Deploy AskDocs"
```

**Option 2: git** (what students know from GitHub):

```bash
git clone https://huggingface.co/spaces/$HF_USER/askdocs hf-askdocs
cp -r Dockerfile .dockerignore requirements.txt app static sample_docs hf-askdocs/
cp hf-space/README.md hf-askdocs/README.md
cd hf-askdocs && git add . && git commit -m "Deploy AskDocs" && git push    # password = your HF write token
```

**Option 3: one command** that does A3 + A4 + A5:

```bash
bash scripts/deploy_hf.sh "$HF_USER/askdocs"
```

### A5. Watch the build

```bash
hf spaces logs "$HF_USER/askdocs" --build -f     # the docker build output, streamed
hf spaces wait "$HF_USER/askdocs" --timeout 15m  # exits 0 when the Space is RUNNING
hf spaces logs "$HF_USER/askdocs"                # the app's own logs (the JSON lines)
```

The Space page shows the same states: Building → Running (or Build error / Runtime error).

### A6. Open and test it

The app lives at `https://<username>-askdocs.hf.space` (the Space page embeds it). The API works there too:

```bash
APP=https://$HF_USER-askdocs.hf.space          # check the exact host on the Space page: ⋮ → Embed this Space
curl -s "$APP/health"
curl -s -X POST "$APP/api/ask" -H "Content-Type: application/json" \
  -d '{"question":"How do I roll back a bad Cloud Run release?"}'
```

### A7. Update it

Change the code, then run the upload (or `git push`) again. Every commit triggers a new build. To restart without a new build: `hf spaces restart "$HF_USER/askdocs"`.

### A8. Stop strangers uploading (optional)

```bash
export ADMIN_TOKEN=$(openssl rand -hex 12); echo "$ADMIN_TOKEN"
hf spaces secrets add "$HF_USER/askdocs" -s ADMIN_TOKEN       # reads the value from your environment
```

Changing a secret restarts the Space. The UI then shows a token box for uploads and deletes.

---

## Part B. Use Google Cloud from the Space (optional)

On Cloud Run the app borrows the identity of `askdocs-sa` with no key. Hugging Face is outside Google Cloud, so it needs a **key file**: a long-lived password for that service account. Treat it like one.

### B1. Prerequisite

Steps 1 to 7 of `DEPLOY_GCP_CLI.md` (or `bash scripts/setup_gcp.sh`) are done, and the vector index is `READY`.

### B2. Create a key for askdocs-sa

```bash
source scripts/env.sh
gcloud iam service-accounts keys create askdocs-key.json --iam-account "$SA_EMAIL"
```

- If this fails with an error naming the constraint `iam.managed.disableServiceAccountKeyCreation` (or `iam.disableServiceAccountKeyCreation`), your organization blocks keys. That's Google's default for organizations created since May 2024. Don't fight it in class: use Part A on Hugging Face and keep the Google Cloud version on Cloud Run.
- `askdocs-key.json` is already in `.gitignore`, `.dockerignore` and `.gcloudignore`. Never commit it and never copy it into the Space repo.

### B3. Give the Space the variables and the secret

The app reads the secret `GCP_SA_KEY_JSON`, writes it to a private temp file and points Google's libraries at it (see `_key_from_env` in `app/config.py`).

```bash
export GCP_SA_KEY_JSON="$(cat askdocs-key.json)"

hf spaces variables add "$HF_USER/askdocs" \
  -e EMBEDDINGS=vertex -e VECTOR_STORE=firestore -e FILE_STORE=gcs -e LLM=gemini \
  -e GOOGLE_CLOUD_PROJECT="$PROJECT_ID" -e GCS_BUCKET="$BUCKET" \
  -e GEMINI_MODEL=gemini-3.5-flash-lite -e GEMINI_LOCATION=global \
  -e EMBED_MODEL=gemini-embedding-001 -e EMBED_LOCATION=us-central1 -e EMBED_DIM=768

hf spaces secrets add "$HF_USER/askdocs" -s GCP_SA_KEY_JSON
```

Web alternative: Space → Settings → Variables and secrets → paste the whole contents of `askdocs-key.json` as the secret `GCP_SA_KEY_JSON`.

Or all of Part B3 plus the upload in one go: `bash scripts/deploy_hf.sh "$HF_USER/askdocs" gcp`.

### B4. Check it

The Space restarts. Then:

```bash
curl -s "$APP/api/info"      # backends: gemini-embedding-001, Firestore vector search, Cloud Storage, gemini-3.5-flash-lite
curl -s -X POST "$APP/api/seed"
```

Cloud Run and the Space now share one Firestore and one bucket: a document uploaded in one shows up in the other.

### B5. Revoke the key after class

```bash
gcloud iam service-accounts keys list --iam-account "$SA_EMAIL" --managed-by user
gcloud iam service-accounts keys delete KEY_ID --iam-account "$SA_EMAIL"
rm askdocs-key.json
hf spaces secrets delete "$HF_USER/askdocs" GCP_SA_KEY_JSON
```

To go back to offline mode, delete the variables too (`hf spaces variables delete "$HF_USER/askdocs" EMBEDDINGS`, and so on), or delete the Space.

## Troubleshooting

| You see | Cause and fix |
|---|---|
| Creating the Docker Space is refused | Docker Spaces need a paid plan (PRO). Free accounts: use a Gradio Space instead |
| Build error | `hf spaces logs USER/askdocs --build`; reproduce with `docker build .` locally |
| Stuck on "Starting", then Runtime error | Port mismatch: `app_port` in README must be `8080` (what the Dockerfile listens on) |
| `PermissionError` writing files | Write under `/tmp` or `$HOME`; the container runs as UID 1000 |
| Uploaded documents vanished | Space restarted; disk is ephemeral. Part B keeps them in Firestore + Cloud Storage |
| 503 "Permission … denied" (Part B) | Key belongs to a different service account, or the roles from Step 7 are missing |
| Startup error "GCP_SA_KEY_JSON … not valid JSON" | Paste the whole key file, including the outer `{ }` |

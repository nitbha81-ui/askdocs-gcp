# Deploying a container to Cloud Run in five steps


## Step 1: install the gcloud CLI

Install the Google Cloud CLI from cloud.google.com/sdk/docs/install (on a Mac, brew install --cask gcloud-cli also works), then open a new terminal and run gcloud --version.

## Step 2: authenticate and set up the project

gcloud auth login logs in for gcloud commands. gcloud auth application-default login gives code on your laptop (Python client libraries) your identity. Then choose the project and default region:

gcloud config set project PROJECT_ID
gcloud config set run/region asia-south1

Enable the APIs: gcloud services enable run.googleapis.com artifactregistry.googleapis.com. Create a Docker repository in Artifact Registry with gcloud artifacts repositories create genai-repo --repository-format=docker --location=asia-south1, and let Docker push to it with gcloud auth configure-docker asia-south1-docker.pkg.dev.

## Step 3: build the image locally

Image names in Artifact Registry have four parts: REGION-docker.pkg.dev/PROJECT_ID/REPOSITORY/IMAGE:TAG. Build with that name and with the platform Cloud Run needs:

docker build --platform linux/amd64 -t asia-south1-docker.pkg.dev/PROJECT_ID/genai-repo/summarizer:1.0 .

Test it the way Cloud Run runs it: docker run --rm -p 8080:8080 IMAGE, then curl localhost:8080/health.

## Step 4: push to Artifact Registry

docker push IMAGE. Check it arrived with gcloud artifacts docker images list asia-south1-docker.pkg.dev/PROJECT_ID/genai-repo --include-tags.

## Step 5: deploy to Cloud Run

gcloud run deploy summarizer --image IMAGE --region asia-south1 --allow-unauthenticated --max-instances 3

The output ends with the Service URL. Run a smoke test against the URL after every deploy. A shortcut is gcloud run deploy SERVICE --source . which uploads the folder to Cloud Build, builds on Google's machines and deploys in one command.

Never deploy the tag latest: deploy a version tag so you know exactly what is running and can roll back.

## Common errors and their fixes

"The user-provided container failed to start and listen on the port defined provided by the PORT=8080 environment variable": the app listens on a fixed port such as 8000, or on 127.0.0.1, or crashes at start-up. Make the app read $PORT and bind 0.0.0.0, or deploy with --port 8000. Check the revision's logs for crashes.

"Container manifest type must support amd64/linux": the image was built on an Apple silicon Mac for arm64. Rebuild with --platform linux/amd64.

"denied: Unauthenticated request ... artifactregistry.repositories.uploadArtifacts": Docker has no credentials for the registry host. Run gcloud auth configure-docker REGION-docker.pkg.dev.

"name unknown: Repository not found": the region or repository name in the image tag doesn't match an existing repository.

"API [run.googleapis.com] not enabled on project": enable it with gcloud services enable run.googleapis.com.

HTTP 403 Forbidden from the service URL: the service is private. Redeploy with --allow-unauthenticated for a public demo.

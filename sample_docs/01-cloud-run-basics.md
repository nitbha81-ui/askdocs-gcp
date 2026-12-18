# Cloud Run basics


## What Cloud Run is

Cloud Run is Google Cloud's serverless container platform. You give it a container image and it gives you an HTTPS URL. Cloud Run starts instances (running copies of your container) when requests arrive and stops them when traffic ends. With min-instances set to 0, a service with no traffic has no running instances and costs nothing for compute.

## The container contract

A container must follow a few rules to run on Cloud Run. It must listen on 0.0.0.0 at the port given in the PORT environment variable, which is 8080 by default. The image must be built for linux/amd64. The service must keep no important state inside the instance, because instances are created and destroyed at any time and several can run at once. Logs should go to stdout or stderr, where Cloud Run forwards them to Cloud Logging. When an instance is shut down, Cloud Run sends SIGTERM and waits about 10 seconds before stopping it.

Cloud Run also sets the environment variables K_SERVICE, K_REVISION and K_CONFIGURATION, so an app can report which service and revision answered a request.

## Scaling settings

Concurrency is the number of requests one instance handles at the same time. The default is 80. An API that mostly waits on an LLM can use high concurrency; CPU-heavy work such as running a model inside the container needs low concurrency, often 1 to 4.

Min instances (default 0) keeps instances warm. Setting it to 1 removes cold starts for the first request but you pay for the idle instance. Max instances (default 100) is the ceiling. Always set max instances on a demo or GenAI service: it caps the bill and protects the quota of the model API you call.

A cold start is the delay when a new instance starts: pulling the image, starting Python and importing libraries. Smaller images, fewer heavy imports, the --cpu-boost flag or min-instances 1 reduce it.

The request timeout defaults to 300 seconds and can be raised to 60 minutes.

## Revisions, rollbacks and canaries

Every deploy, and every settings change, creates a new revision: an immutable snapshot of the image and its settings, with a name such as summarizer-00003-xyz. Cloud Run routes traffic to revisions.

To roll back a bad release, send all traffic to an earlier revision:

gcloud run services update-traffic summarizer --region asia-south1 --to-revisions summarizer-00001-abc=100

To send traffic back to the newest revision use --to-latest. For a canary release, send 10 percent of traffic to the newest revision with --to-revisions LATEST=10. List revisions with: gcloud run revisions list --service summarizer --region asia-south1.

## Public or private

A service deployed with --allow-unauthenticated can be called by anyone with the URL. Without it, callers need an identity token and the Cloud Run Invoker role; an anonymous request gets HTTP 403 Forbidden.

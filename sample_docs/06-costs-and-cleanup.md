# Costs, free tiers and cleaning up


## Google Cloud free trial

New Google Cloud customers get a free trial: 300 US dollars of credit to use within 90 days. The trial ends when the credit is spent or 90 days pass. During the trial you also get the Free Tier, which some products keep offering every month after the trial. Free trial credits can't be used for partner models such as Claude offered as managed APIs on Vertex AI; Gemini is covered.

## Monthly free tiers that matter for this course

Cloud Run, request-based billing: 2 million requests, 180,000 vCPU-seconds and 360,000 GiB-seconds of memory per month, per billing account. After that, about 0.000024 US dollars per vCPU-second, 0.0000025 per GiB-second and 0.40 per million requests in tier-1 regions.

Artifact Registry: 0.5 GB of storage per month. Delete old image tags you no longer need.

Firestore: 1 GB of storage, plus a daily allowance of reads, writes and deletes.

Cloud Logging: a monthly ingestion allowance that course projects stay far below.

## What a demo costs

A class demo of a summariser or RAG app on Cloud Run stays inside the free tiers for Cloud Run, Firestore and Artifact Registry. Gemini calls cost fractions of a cent each: a RAG answer with about 2,000 input tokens and 200 output tokens on a Flash-Lite model is well under a tenth of a US cent. Embedding a few hundred document chunks costs cents. A realistic total for a class is under a few US dollars, which the free trial covers.

## What runs up a bill

Leaving min-instances above 0, which keeps an instance billed around the clock; a very high max-instances together with a script stuck in a loop; GPU hardware left running on a Space or VM; and forgetting to delete things after class.

## Budget alert

Before deploying anything, create a budget alert: Billing, Budgets and alerts, Create budget, for example 5 US dollars with an alert at 50 percent.

## Cleaning up

Delete the Cloud Run service: gcloud run services delete SERVICE --region REGION.
Delete the image repository: gcloud artifacts repositories delete REPO --location REGION.
Delete the bucket and its files: gcloud storage rm --recursive gs://BUCKET.
Pause or delete Spaces: hf spaces pause OWNER/NAME.
Or shut down the whole project: gcloud projects delete PROJECT_ID (recoverable for 30 days).

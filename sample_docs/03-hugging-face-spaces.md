# Hugging Face Spaces


## What a Space is

A Space is a Git repository on the Hugging Face Hub plus a machine that runs it. Every push triggers a build. The YAML block at the top of the Space's README.md (between two lines of three dashes) tells Spaces how to run the repository.

## Types of Spaces

Gradio Spaces (sdk: gradio) run app.py with Gradio installed; no Dockerfile is needed. Pin sdk_version so a new Gradio release cannot break the demo.

Docker Spaces (sdk: docker) build the Dockerfile in the repository and run the container. Streamlit is no longer a built-in SDK since April 2025: a Streamlit app is created from the Streamlit Docker template, which is a Docker Space on port 8501.

Static Spaces (sdk: static) serve HTML, CSS and JavaScript files.

## Rules for a Docker Space

Spaces sends web traffic to one port, app_port in the README, which is 7860 when not set. The app must listen on 0.0.0.0 at that port. Spaces runs the container as user ID 1000, so files the app writes must belong to that user or writes fail with Permission denied. Only one port is public.

## Secrets and variables

Settings, Variables and secrets: Variables are public settings and are copied when someone duplicates the Space. Secrets are private, arrive as environment variables at run time, and are not copied to duplicates. API keys always go in Secrets, never in the repository. From the terminal: hf spaces secrets add OWNER/SPACE -s NAME.

## Plans and hardware

Static Spaces are free for everyone. Gradio and Docker Spaces need a PRO account (9 US dollars a month) or a Team or Enterprise organisation, except that a free account can host up to two Gradio Spaces on ZeroGPU hardware. ZeroGPU shares GPUs between Gradio Spaces: the app runs on CPU and borrows a GPU only inside functions marked @spaces.GPU. CPU Basic hardware is 2 vCPU and 16 GB of RAM. Paid hardware such as T4, L4 and A100 GPUs is billed per hour while the Space runs; pause the Space to stop billing.

The access token used by hf auth login is free; create one with write permission in Settings, Access Tokens.

## Useful commands

hf auth login
hf repos create OWNER/NAME --type space --space-sdk gradio --flavor zero-a10g
hf upload OWNER/NAME . --repo-type space
hf spaces logs OWNER/NAME --build
hf spaces pause OWNER/NAME

The direct URL of a Space is https://OWNER-NAME.hf.space. Every Gradio app is also an API that gradio_client can call.

## Spaces or Cloud Run?

Spaces is the fastest way to share a demo. Cloud Run is built for production: autoscaling across many instances, IAM, private networking, logs and metrics, next to Vertex AI and Firestore. Teams often prototype on Spaces and move the same container to Cloud Run.

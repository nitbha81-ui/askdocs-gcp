# AskDocs - container for Cloud Run
# Build for Cloud Run's x86-64 machines, even on an Apple silicon Mac:
#   docker build --platform linux/amd64 -t askdocs:1.0 .
# Run locally, fully offline (no Google Cloud account):
#   docker run --rm -p 8080:8080 askdocs:1.0        -> http://localhost:8080

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN useradd --create-home --uid 1000 appuser
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=appuser:appuser app ./app
COPY --chown=appuser:appuser static ./static
COPY --chown=appuser:appuser sample_docs ./sample_docs

USER appuser

# Cloud Run sets PORT (8080 by default); this default is for local runs.
ENV PORT=8080 \
    LOCAL_FILES_DIR=/tmp/askdocs-files
EXPOSE 8080

# exec: uvicorn becomes PID 1 and gets Cloud Run's SIGTERM directly
CMD exec fastapi run app/main.py --host 0.0.0.0 --port ${PORT}

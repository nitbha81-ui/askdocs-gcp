#!/usr/bin/env bash
# AskDocs - one-time observability setup on Google Cloud (safe to re-run)
# =======================================================================
# Run from the project folder AFTER setup_gcp.sh:   bash scripts/setup_observability.sh
#
# What it creates, and what it costs:
#
#   1. A Firestore TTL policy on traces.expire_at
#      The app writes one trace document per request for the /dashboard page. The TTL policy
#      deletes each one TRACE_TTL_DAYS (7) days later, so the collection never grows.
#      Cost: TTL deletes are billed like normal deletes (fractions of a cent per 100,000);
#      a class demo creates a few hundred traces.
#
#   2. Six log-based metrics, read from the app's "request_trace" JSON log lines:
#        askdocs_ttfb_ms, askdocs_ttft_ms, askdocs_tpot_ms, askdocs_e2e_ms   (distributions)
#        askdocs_output_tokens                                             (distribution)
#        askdocs_requests                                                  (count by kind/status)
#      Why log-based metrics? The app already writes every number to Cloud Logging, so Cloud
#      Monitoring can chart percentiles from those lines with NO code change and NO metrics SDK.
#      Cost: user-defined log-based metrics are billed as Monitoring data, which has a monthly
#      free allotment per billing account; a demo's handful of points per minute stays far below.
#      They only count log lines written AFTER they exist: create them before the demo.
#
#   3. A Cloud Monitoring dashboard "AskDocs: request lifecycle" (dashboards are free):
#      our TTFT/E2E/TPOT/TTFB percentiles and request rates, next to Cloud Run's built-in
#      request count, latency and instance count.
#
# Deliberately NOT created: alerting policies (they carry a monthly charge per condition) and
# Cloud Trace exports (Cloud Run already sends its own request traces; our log lines link to them).
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/env.sh
[[ "$PROJECT_ID" != "your-project-id" ]] || { echo "Edit scripts/env.sh first: set PROJECT_ID." >&2; exit 1; }
gcloud config set project "$PROJECT_ID" >/dev/null

echo "==> 1. Firestore TTL policy: traces.expire_at"
gcloud firestore fields ttls update expire_at \
  --collection-group=traces --enable-ttl --database="(default)" --async

echo "==> 2. Log-based metrics from the request_trace log lines"
for f in observability/log_metrics/*.json; do
  name=$(basename "$f" .json)
  if [[ "$SERVICE" != "askdocs" ]]; then           # the filters name the service; follow env.sh
    tmp=$(mktemp); sed "s/service_name=\\\\\"askdocs\\\\\"/service_name=\\\\\"${SERVICE}\\\\\"/" "$f" > "$tmp"; f="$tmp"
  fi
  if gcloud logging metrics describe "$name" >/dev/null 2>&1; then
    gcloud logging metrics update "$name" --config-from-file="$f" >/dev/null && echo "    updated $name"
  else
    gcloud logging metrics create "$name" --config-from-file="$f" >/dev/null && echo "    created $name"
  fi
done

echo "==> 3. Cloud Monitoring dashboard"
if gcloud monitoring dashboards list --filter='displayName="AskDocs: request lifecycle"' --format='value(name)' | grep -q .; then
  echo "    already exists (delete it in the console to recreate)"
else
  gcloud monitoring dashboards create --config-from-file=observability/monitoring_dashboard.json >/dev/null
  echo "    created"
fi

URL=$(gcloud run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)' 2>/dev/null || true)
echo
echo "Done. Where to look during the demo:"
echo "  App's own lifecycle dashboard:  ${URL:-<service URL>}/dashboard"
echo "  Cloud Monitoring dashboard:     https://console.cloud.google.com/monitoring/dashboards?project=${PROJECT_ID}"
echo "  Trace log lines:                https://console.cloud.google.com/logs/query;query=jsonPayload.event%3D%22request_trace%22?project=${PROJECT_ID}"
echo "  Cloud Run's own traces:         https://console.cloud.google.com/traces/list?project=${PROJECT_ID}"

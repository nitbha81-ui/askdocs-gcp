# AskDocs - one-time observability setup (PowerShell twin of setup_observability.sh)
# =================================================================================
# From the askdocs-gcp folder, after setup_gcp:
#     . .\scripts\env.ps1
#     .\scripts\setup_observability.ps1
# Creates: a Firestore TTL policy on traces.expire_at, six log-based metrics read from the
# app's request_trace log lines, and the Cloud Monitoring dashboard "AskDocs: request lifecycle".
# See setup_observability.sh for what each piece is for and what it costs.
$ErrorActionPreference = "Stop"
if (-not $PROJECT_ID -or $PROJECT_ID -eq "your-project-id") { throw "Run . .\scripts\env.ps1 first (and set PROJECT_ID in it)." }
gcloud config set project $PROJECT_ID | Out-Null

Write-Host "==> 1. Firestore TTL policy: traces.expire_at"
gcloud firestore fields ttls update expire_at --collection-group=traces --enable-ttl --database="(default)" --async

Write-Host "==> 2. Log-based metrics"
Get-ChildItem observability\log_metrics\*.json | ForEach-Object {
  $name = $_.BaseName
  $file = $_.FullName
  if ($SERVICE -and $SERVICE -ne "askdocs") {
    $tmp = New-TemporaryFile
    (Get-Content $file -Raw) -replace 'service_name=\\"askdocs\\"', "service_name=\`"$SERVICE\`"" | Set-Content $tmp
    $file = $tmp.FullName
  }
  gcloud logging metrics describe $name 2>$null | Out-Null
  if ($LASTEXITCODE -eq 0) { gcloud logging metrics update $name --config-from-file=$file | Out-Null; Write-Host "    updated $name" }
  else { gcloud logging metrics create $name --config-from-file=$file | Out-Null; Write-Host "    created $name" }
}

Write-Host "==> 3. Cloud Monitoring dashboard"
$existing = gcloud monitoring dashboards list --filter='displayName="AskDocs: request lifecycle"' --format='value(name)'
if ($existing) { Write-Host "    already exists (delete it in the console to recreate)" }
else { gcloud monitoring dashboards create --config-from-file=observability\monitoring_dashboard.json | Out-Null; Write-Host "    created" }

Write-Host ""
Write-Host "Cloud Monitoring dashboard: https://console.cloud.google.com/monitoring/dashboards?project=$PROJECT_ID"
Write-Host "Trace log lines:            https://console.cloud.google.com/logs/query;query=jsonPayload.event%3D%22request_trace%22?project=$PROJECT_ID"

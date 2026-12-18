# AskDocs - names used by every command (PowerShell twin of env.sh).
# Edit PROJECT_ID, then, from the askdocs-gcp folder:   . .\scripts\env.ps1
# (note the dot and space at the start: it keeps the variables in your window)

$PROJECT_ID = "your-project-id"            # gcloud projects list -> PROJECT_ID column
$REGION     = "asia-south1"                # Mumbai: Cloud Run, Firestore and the bucket live here
$SERVICE    = "askdocs"
$REPO       = "genai-repo"                 # Artifact Registry repository
$BUCKET     = "$PROJECT_ID-askdocs"        # Cloud Storage bucket for uploaded files
$SA_NAME    = "askdocs-sa"
$SA_EMAIL   = "$SA_NAME@$PROJECT_ID.iam.gserviceaccount.com"
$EMBED_DIM  = "768"                        # must match the Firestore vector index
$IMAGE_BASE = "$REGION-docker.pkg.dev/$PROJECT_ID/$REPO/$SERVICE"

if ($PROJECT_ID -eq "your-project-id") { Write-Warning "Edit scripts\env.ps1 first: set PROJECT_ID." }
Write-Host "PROJECT_ID=$PROJECT_ID  REGION=$REGION  BUCKET=$BUCKET"
Write-Host "SA_EMAIL=$SA_EMAIL"
Write-Host "IMAGE_BASE=$IMAGE_BASE"

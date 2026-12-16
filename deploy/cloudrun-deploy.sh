#!/usr/bin/env bash
# Deploy (or update) the EmployExpress API on Google Cloud Run, plus its two Cloud Scheduler
# jobs: the nightly backup and the hourly discovery run. Run it from the repo root in Google Cloud Shell, which already has gcloud:
#
#   bash deploy/cloudrun-deploy.sh
#
# The first run asks for your Turso database URL and token and writes .env.cloud with fresh
# secrets. Later runs reuse .env.cloud, so updating is: git pull && bash deploy/cloudrun-deploy.sh
set -euo pipefail

REGION="${EE_REGION:-asia-south1}"   # Mumbai
SERVICE=employexpress-api
ENV_FILE=.env.cloud

PROJECT="$(gcloud config get-value project 2>/dev/null || true)"
if [ -z "$PROJECT" ]; then
  echo "No Google Cloud project selected. Run: gcloud config set project <your-project-id>" >&2
  exit 1
fi
echo "Deploying to project $PROJECT in $REGION"

if [ ! -f "$ENV_FILE" ]; then
  echo
  echo "First run: creating $ENV_FILE. Paste the values from the Turso dashboard."
  read -rp "Turso database URL (libsql://...): " turso_url
  read -rsp "Turso auth token (hidden): " turso_token; echo
  read -rsp "Groq API key to share with everyone (optional, Enter to skip): " llm_key; echo
  {
    echo "# EmployExpress Cloud Run settings. Keep a private copy; never commit this file."
    python3 scripts/gen_keys.py
    echo "EE_CRON_SECRET=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
    echo "EE_DATABASE_URL=$turso_url"
    echo "EE_DATABASE_AUTH_TOKEN=$turso_token"
    echo "EE_SECURE_COOKIES=true"
    echo "EE_MAX_USERS=4"
    echo "EE_ALLOW_SIGNUP=true"
    echo "EE_TIMEZONE=Asia/Kolkata"
    echo "EE_LLM_API_KEY=$llm_key"
    echo "# Nightly backups to Cloudflare R2 (see docs/deploy-serverless.md, step 5)."
    echo "EE_BACKUP_S3_ENDPOINT="
    echo "EE_BACKUP_S3_REGION=auto"
    echo "EE_BACKUP_S3_BUCKET="
    echo "EE_BACKUP_S3_ACCESS_KEY="
    echo "EE_BACKUP_S3_SECRET_KEY="
  } > "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  echo "Wrote $ENV_FILE. Copy it to your password manager now."
fi

gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com cloudscheduler.googleapis.com --quiet

# New projects build with the default compute service account, which no longer gets build
# permissions automatically. Grant it the Cloud Run Builder role once (it can read the uploaded
# source, write logs and push the image).
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT" --format 'value(projectNumber)')"
BUILD_SA="$(gcloud builds get-default-service-account --format 'value(serviceAccountEmail)' \
  2>/dev/null || true)"
BUILD_SA="${BUILD_SA##*/}"
[ -n "$BUILD_SA" ] || BUILD_SA="$PROJECT_NUMBER-compute@developer.gserviceaccount.com"
has_role="$(gcloud projects get-iam-policy "$PROJECT" --flatten 'bindings[].members' \
  --filter "bindings.role=roles/run.builder AND bindings.members=serviceAccount:$BUILD_SA" \
  --format 'value(bindings.role)')"
if [ -z "$has_role" ]; then
  echo "Granting Cloud Run Builder to the build service account $BUILD_SA"
  gcloud projects add-iam-policy-binding "$PROJECT" \
    --member "serviceAccount:$BUILD_SA" --role roles/run.builder \
    --condition None --quiet >/dev/null
  echo "Waiting a minute for the new permission to take effect..."
  sleep 60
fi

# Cloud Run takes env vars as YAML; skip comments and empty values.
yaml="$(mktemp)"
policy="$(mktemp)"
trap 'rm -f "$yaml" "$policy"' EXIT
python3 - "$ENV_FILE" > "$yaml" <<'PY'
import json, sys
for line in open(sys.argv[1]):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    key, value = line.split("=", 1)
    if value:
        print(f"{key}: {json.dumps(value)}")
PY

# At most one small instance keeps it inside the free tier; it scales to zero when idle.
gcloud run deploy "$SERVICE" \
  --source backend \
  --region "$REGION" \
  --allow-unauthenticated \
  --min-instances 0 --max-instances 1 \
  --cpu 1 --memory 512Mi --timeout 900 \
  --env-vars-file "$yaml" \
  --quiet

URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --format 'value(status.url)')"

# Keep only the newest images, so the 0.5 GB of free Artifact Registry storage never fills up.
cat > "$policy" <<'JSON'
[
  {"name": "keep-latest", "action": {"type": "Keep"}, "mostRecentVersions": {"keepCount": 2}},
  {"name": "delete-rest", "action": {"type": "Delete"}, "condition": {"tagState": "any"}}
]
JSON
gcloud artifacts repositories set-cleanup-policies cloud-run-source-deploy \
  --location "$REGION" --policy "$policy" --no-dry-run --quiet ||
  echo "Note: couldn't set the image cleanup policy; delete old images by hand if storage grows."

# Cloud Scheduler gives 3 jobs free per billing account; EmployExpress uses two.
CRON_SECRET="$(grep '^EE_CRON_SECRET=' "$ENV_FILE" | cut -d= -f2-)"
schedule_job() {  # name, cron schedule, job path, attempt deadline
  local name="$1" schedule="$2" path="$3" deadline="$4" verb header_flag
  if gcloud scheduler jobs describe "$name" --location "$REGION" >/dev/null 2>&1; then
    verb=update
    header_flag=--update-headers
  else
    verb=create
    header_flag=--headers
  fi
  gcloud scheduler jobs "$verb" http "$name" \
    --location "$REGION" \
    --schedule "$schedule" --time-zone "Asia/Kolkata" \
    --uri "$URL/api/jobs/$path" --http-method POST \
    "$header_flag" "X-EE-Cron-Secret=$CRON_SECRET" \
    --attempt-deadline "$deadline" \
    --quiet
}
# Nightly backup at 03:00 IST.
schedule_job employexpress-backup "0 3 * * *" backup 600s
# Hourly discovery: alert emails, watched companies that are due (each once a day), job
# descriptions. Each run stops after EE_DISCOVERY_BUDGET_SECONDS (600) and leaves the rest.
schedule_job employexpress-tick "5 * * * *" tick 900s

echo
echo "API is live at $URL  (check $URL/api/health)"
echo "Next: set API_ORIGIN=$URL in your Cloudflare Pages project (docs/deploy-serverless.md, step 4)."

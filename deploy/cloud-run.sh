#!/usr/bin/env bash
# Deploy the auditor to Google Cloud Run. Run it from the repo root in Cloud Shell:
#
#   bash deploy/cloud-run.sh <project-id>
#
# It enables the APIs it needs, stores your Matilda key in Secret Manager (asked
# for once, never written to disk), builds the Dockerfile with Cloud Build and
# deploys a public service in Sydney. Safe to run again: later runs redeploy the
# latest code and keep the stored key.
set -euo pipefail

PROJECT="${1:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-australia-southeast1}"
SERVICE="${SERVICE:-privacy-policy-checker}"

if [[ -z "$PROJECT" ]]; then
  echo "Usage: bash deploy/cloud-run.sh <project-id>" >&2
  exit 1
fi
gcloud config set project "$PROJECT" >/dev/null
echo "Project: $PROJECT   Region: $REGION   Service: $SERVICE"

echo "Enabling APIs (first run takes a minute)..."
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com

PROJECT_NUMBER="$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')"
RUNTIME_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"

# Source deploys build with the default compute service account. New projects
# no longer give it broad access, so grant the Cloud Run Builder role it needs
# to read the uploaded source, push the image and write build logs.
echo "Granting the build service account the Cloud Run Builder role..."
gcloud projects add-iam-policy-binding "$PROJECT" \
  --member="serviceAccount:${RUNTIME_SA}" --role=roles/run.builder \
  --condition=None >/dev/null

# Create a secret from a hidden prompt, unless it already exists.
ensure_secret() {
  local name="$1" prompt="$2" value
  if gcloud secrets describe "$name" >/dev/null 2>&1; then
    echo "Secret $name already exists, keeping it."
  else
    read -r -s -p "$prompt: " value
    echo
    if [[ -z "$value" ]]; then
      echo "Nothing entered for $name, stopping." >&2
      exit 1
    fi
    printf '%s' "$value" | gcloud secrets create "$name" --replication-policy=automatic --data-file=-
  fi
  gcloud secrets add-iam-policy-binding "$name" \
    --member="serviceAccount:${RUNTIME_SA}" --role=roles/secretmanager.secretAccessor >/dev/null
}

ensure_secret matilda-api-key "Paste your Matilda API key (input hidden)"

echo "Building and deploying (about 3 to 5 minutes)..."
gcloud run deploy "$SERVICE" \
  --source . --quiet \
  --region "$REGION" \
  --allow-unauthenticated \
  --min-instances 0 \
  --max-instances 1 \
  --memory 512Mi \
  --timeout 120 \
  --set-secrets "MATILDA_API_KEY=matilda-api-key:latest" \
  --set-env-vars "AUDITS_PER_HOUR_PER_IP=10,AUDITS_PER_DAY=100"

URL="$(gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)')"
echo
echo "Live at: $URL"
echo "Check it: curl $URL/healthz"

#!/usr/bin/env bash
# One-time setup of the NEW MumineenMiqats GCP project (separate from
# etched-memories-app, which hosts the Chicago miqat-list on master).
#
# Creates: APIs, Artifact Registry repo, Firestore (Native) database, a
# deployer service account for GitHub Actions (Workload Identity Federation,
# only for this repo's `public` branch), a runtime service account, and
# empty Secret Manager secrets for the app to read.
#
# Prerequisites: the project exists with billing linked, and `gcloud` is
# logged in as an owner of it.
#
# Usage: PROJECT_ID=<new-project-id> ./gcp/setup.sh
set -euo pipefail

PROJECT_ID="${PROJECT_ID:?set PROJECT_ID to the new MumineenMiqats project id}"
REGION="${REGION:-us-central1}"
REPOSITORY="mumineen-miqats"
DEPLOYER_SA_NAME="github-deployer"
RUNTIME_SA_NAME="mumineen-miqats-runtime"
POOL_NAME="github-pool"
PROVIDER_NAME="github-provider"
GITHUB_REPO="etchedmemories53-lab/miqat-list"
GITHUB_BRANCH_REF="refs/heads/public"

if [ "$PROJECT_ID" = "etched-memories-app" ]; then
  echo "Refusing: that's the Chicago/Etched Memories project. Use the new MumineenMiqats project." >&2
  exit 1
fi

DEPLOYER_SA="${DEPLOYER_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
RUNTIME_SA="${RUNTIME_SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

echo "==> Enabling APIs..."
gcloud services enable run.googleapis.com artifactregistry.googleapis.com iamcredentials.googleapis.com \
  iam.googleapis.com firestore.googleapis.com secretmanager.googleapis.com generativelanguage.googleapis.com \
  --project="$PROJECT_ID"

echo "==> Artifact Registry..."
gcloud artifacts repositories describe "$REPOSITORY" --project="$PROJECT_ID" --location="$REGION" >/dev/null 2>&1 || \
  gcloud artifacts repositories create "$REPOSITORY" --project="$PROJECT_ID" --repository-format=docker \
    --location="$REGION" --description="MumineenMiqats"

echo "==> Firestore (Native mode - a one-way choice, so only created if missing)..."
gcloud firestore databases describe --database="(default)" --project="$PROJECT_ID" >/dev/null 2>&1 || \
  gcloud firestore databases create --project="$PROJECT_ID" --location="$REGION" --type=firestore-native

# Rate-limit counters expire on their own.
gcloud firestore fields ttls update expires_at --collection-group=rate_limits --enable-ttl \
  --project="$PROJECT_ID" --quiet >/dev/null 2>&1 || echo "  (TTL policy: set it later in the console if this failed)"

for SA_NAME in "$DEPLOYER_SA_NAME" "$RUNTIME_SA_NAME"; do
  SA="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
  if ! gcloud iam service-accounts describe "$SA" --project="$PROJECT_ID" >/dev/null 2>&1; then
    echo "==> Creating service account $SA_NAME..."
    gcloud iam service-accounts create "$SA_NAME" --project="$PROJECT_ID" --display-name="$SA_NAME"
    for _ in 1 2 3 4 5; do
      gcloud iam service-accounts describe "$SA" --project="$PROJECT_ID" >/dev/null 2>&1 && break
      sleep 5
    done
  fi
done

echo "==> Deployer roles..."
for ROLE in run.admin artifactregistry.writer; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:${DEPLOYER_SA}" \
    --role="roles/${ROLE}" --condition=None >/dev/null
done
gcloud iam service-accounts add-iam-policy-binding "$RUNTIME_SA" --project="$PROJECT_ID" \
  --member="serviceAccount:${DEPLOYER_SA}" --role="roles/iam.serviceAccountUser" >/dev/null

echo "==> Runtime roles (Firestore read/write only)..."
gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:${RUNTIME_SA}" \
  --role="roles/datastore.user" --condition=None >/dev/null

echo "==> Secrets (values added separately - see README)..."
for SECRET in mumineen-app-secret-key mumineen-google-client-secret mumineen-gemini-api-key; do
  gcloud secrets describe "$SECRET" --project="$PROJECT_ID" >/dev/null 2>&1 || \
    gcloud secrets create "$SECRET" --project="$PROJECT_ID" --replication-policy=automatic
  gcloud secrets add-iam-policy-binding "$SECRET" --project="$PROJECT_ID" \
    --member="serviceAccount:${RUNTIME_SA}" --role="roles/secretmanager.secretAccessor" >/dev/null
done
if ! gcloud secrets versions list mumineen-app-secret-key --project="$PROJECT_ID" --format="value(name)" | grep -q .; then
  openssl rand -hex 32 | tr -d '\n' | gcloud secrets versions add mumineen-app-secret-key --project="$PROJECT_ID" --data-file=-
fi

echo "==> Workload Identity Federation (this repo's public branch only)..."
gcloud iam workload-identity-pools describe "$POOL_NAME" --project="$PROJECT_ID" --location=global >/dev/null 2>&1 || \
  gcloud iam workload-identity-pools create "$POOL_NAME" --project="$PROJECT_ID" --location=global \
    --display-name="GitHub Actions"
gcloud iam workload-identity-pools providers describe "$PROVIDER_NAME" --project="$PROJECT_ID" --location=global \
  --workload-identity-pool="$POOL_NAME" >/dev/null 2>&1 || \
  gcloud iam workload-identity-pools providers create-oidc "$PROVIDER_NAME" --project="$PROJECT_ID" \
    --location=global --workload-identity-pool="$POOL_NAME" --display-name="GitHub (miqat-list public)" \
    --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref" \
    --attribute-condition="assertion.repository=='${GITHUB_REPO}' && assertion.ref=='${GITHUB_BRANCH_REF}'" \
    --issuer-uri="https://token.actions.githubusercontent.com"

PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format="value(projectNumber)")
gcloud iam service-accounts add-iam-policy-binding "$DEPLOYER_SA" --project="$PROJECT_ID" \
  --role="roles/iam.workloadIdentityUser" \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL_NAME}/attribute.repository/${GITHUB_REPO}" >/dev/null

WIF_PROVIDER=$(gcloud iam workload-identity-pools providers describe "$PROVIDER_NAME" --project="$PROJECT_ID" \
  --location=global --workload-identity-pool="$POOL_NAME" --format="value(name)")

cat <<EOF

Done. In GitHub: Settings > Environments > New environment "public"
(Deployment branches: selected branches -> public). Add these VARIABLES there,
not at repo level (repo level belongs to the Chicago app on master):

  GCP_PROJECT_ID                 = ${PROJECT_ID}
  GCP_REGION                     = ${REGION}
  GCP_AR_REPOSITORY              = ${REPOSITORY}
  GCP_SERVICE_ACCOUNT            = ${DEPLOYER_SA}
  GCP_RUNTIME_SERVICE_ACCOUNT    = ${RUNTIME_SA}
  GCP_WORKLOAD_IDENTITY_PROVIDER = ${WIF_PROVIDER}
  GOOGLE_CLIENT_ID               = <OAuth client id from this project>
  ALLOWED_EMAILS                 = <admin emails, comma-separated>

Then add the secret values in Secret Manager:
  printf '%s' '<gemini key>'          | gcloud secrets versions add mumineen-gemini-api-key       --project=${PROJECT_ID} --data-file=-
  printf '%s' '<oauth client secret>' | gcloud secrets versions add mumineen-google-client-secret --project=${PROJECT_ID} --data-file=-
EOF

#!/usr/bin/env bash
set -euo pipefail

# Nightly PostgreSQL backup to private AWS S3 with 14-day retention.
# Usage: /opt/doccrm/infra/scripts/backup_pg_to_s3.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INFRA_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ENV_FILE="${ENV_FILE:-$INFRA_DIR/.env}"

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
fi

: "${AWS_S3_BUCKET:?AWS_S3_BUCKET must be set}"
: "${AWS_REGION:=ap-south-1}"
: "${POSTGRES_USER:=doccrm}"
: "${POSTGRES_DB:=doccrm}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
TMP_FILE="$(mktemp "/tmp/doccrm-${STAMP}-XXXXXX.dump")"
trap 'rm -f "$TMP_FILE"' EXIT

docker compose --env-file "$ENV_FILE" -f "$INFRA_DIR/docker-compose.prod.yml" \
  exec -T postgres pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$TMP_FILE"

S3_PREFIX="s3://${AWS_S3_BUCKET}/backups/postgres"
aws s3 cp "$TMP_FILE" "${S3_PREFIX}/${POSTGRES_DB}-${STAMP}.dump" \
  --region "$AWS_REGION" \
  --sse AES256 \
  --only-show-errors

# Prune backups older than 14 days (also pair with an S3 Lifecycle rule).
CUTOFF_EPOCH="$(date -u -d '14 days ago' +%s)"
aws s3 ls "${S3_PREFIX}/" --region "$AWS_REGION" | while read -r fdate ftime _ fname; do
  [[ -z "${fname:-}" ]] && continue
  file_epoch="$(date -u -d "${fdate} ${ftime}" +%s 2>/dev/null || echo 0)"
  if [[ "$file_epoch" -gt 0 && "$file_epoch" -lt "$CUTOFF_EPOCH" ]]; then
    aws s3 rm "${S3_PREFIX}/${fname}" --region "$AWS_REGION" --only-show-errors
  fi
done

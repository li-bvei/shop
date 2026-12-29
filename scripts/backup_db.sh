#!/usr/bin/env bash
# Daily automated compressed MySQL backup for Docker Compose deployment.
# Keeps last 30 days locally in ./db_backups/auto/ and optionally uploads to
# an rclone remote (e.g. Cloudflare R2 free tier) when RCLONE_TARGET is set.
#
# Crontab example (daily 03:30 JST):
#   30 3 * * * /www/wwwroot/shop/scripts/backup_db.sh >> /var/log/shop_backup.log 2>&1
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ -f ".env" ]]; then
  set -a
  source .env
  set +a
fi

BACKUP_DIR="${ROOT_DIR}/db_backups/auto"
mkdir -p "$BACKUP_DIR"
STAMP="$(date +%Y%m%d_%H%M%S)"
OUT_FILE="${BACKUP_DIR}/shop_${STAMP}.sql.gz"

docker compose exec -T db mysqldump \
  --single-transaction --routines --triggers --quick \
  -u"${MYSQL_USER:-root}" -p"${MYSQL_PASSWORD:-${MYSQL_ROOT_PASSWORD}}" \
  "${MYSQL_DATABASE:-store_admin}" | gzip -9 > "${OUT_FILE}"

# Basic integrity check: gzip archive must be readable and non-empty
gzip -t "${OUT_FILE}"
test -s "${OUT_FILE}"
echo "[$(date -Iseconds)] Backup OK: ${OUT_FILE} ($(du -h "${OUT_FILE}" | cut -f1))"

# Optional offsite upload (e.g. RCLONE_TARGET="r2:shop-backups")
if [[ -n "${RCLONE_TARGET:-}" ]] && command -v rclone >/dev/null 2>&1; then
  rclone copy "${OUT_FILE}" "${RCLONE_TARGET}"
  echo "[$(date -Iseconds)] Uploaded to ${RCLONE_TARGET}"
fi

# Retain last 30 days locally
find "${BACKUP_DIR}" -name 'shop_*.sql.gz' -mtime +30 -delete

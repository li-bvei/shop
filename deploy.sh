#!/usr/bin/env bash
# Safe, fast-forward-only deployment script with pre-migration DB backup
# and strict /api/health/ assertion (replaces old git reset --hard flow).
set -euo pipefail

BRANCH="${1:-main}"
cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> Checking clean tracked git working tree"
if [[ -n "$(git status --porcelain --untracked-files=no)" ]]; then
  echo "ERROR: Server working tree has tracked local modifications. Aborting deploy." >&2
  exit 1
fi

echo "==> Fast-forward pulling origin/${BRANCH}"
git fetch origin "${BRANCH}"
git checkout "${BRANCH}"
git pull --ff-only origin "${BRANCH}"
echo "==> Now at: $(git log -1 --oneline)"

if [[ -x "./scripts/backup_db.sh" ]]; then
  echo "==> Running pre-migration database backup"
  ./scripts/backup_db.sh
fi

if [[ "${SKIP_BUILD:-0}" != "1" ]]; then
  echo "==> Building images (set SKIP_BUILD=1 when uploading pre-built images from Mac per 04_DEPLOYMENT_RUNBOOK.md)"
  docker compose build backend frontend
fi

echo "==> Running migrations"
docker compose run --rm backend python manage.py migrate

echo "==> Starting containers"
docker compose up -d

echo "==> Verifying /api/health/"
docker compose exec -T backend python manage.py check
HEALTH_HOST="${HEALTH_HOST:-shop-stamp.com}"
for i in 1 2 3 4 5; do
  code=$(curl -s -o /dev/null -w '%{http_code}' -H "Host: ${HEALTH_HOST}" http://127.0.0.1:8082/api/health/ || true)
  if [[ "$code" == "200" ]]; then
    echo "    /api/health/ -> 200 OK"
    echo "==> Deploy succeeded."
    exit 0
  fi
  sleep 2
done

echo "ERROR: /api/health/ failed (last status: ${code:-none})" >&2
exit 1

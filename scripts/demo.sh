#!/usr/bin/env bash
# Komutu yalnızca demo veritabanına karşı çalıştırır; gerçek veritabanına asla bağlanmaz.
#   scripts/demo.sh python manage.py migrate
#   scripts/demo.sh pytest -q
set -euo pipefail

DEMO_DB="site_yonetim_demo"
DEMO_URL="postgres://site_yonetim_app@localhost:5432/${DEMO_DB}"
export DATABASE_URL="${DEMO_DATABASE_URL:-$DEMO_URL}"

name="${DATABASE_URL##*/}"
name="${name%%\?*}"
if [[ "$name" != "$DEMO_DB" ]]; then
  echo "Reddedildi: veritabanı '${name}', beklenen '${DEMO_DB}'." >&2
  exit 2
fi
if [[ $# -eq 0 ]]; then
  echo "Kullanım: scripts/demo.sh <komut> [değişkenler]" >&2
  exit 2
fi

cd "$(dirname "$0")/.."
export PATH="$PWD/.venv/bin:$PATH"
exec "$@"

#!/usr/bin/env bash
# Komutu yalnızca izin verilen demo veritabanlarından birine karşı çalıştırır; gerçek veritabanına asla bağlanmaz.
#   scripts/demo.sh python manage.py migrate
#   scripts/demo.sh pytest -q
# Aynı anda ikinci bir çalışma klasörü kullanılıyorsa (testler de ayrı veritabanında çalışır):
#   DEMO_DB=site_yonetim_demo_masaustu scripts/demo.sh pytest -q
set -euo pipefail

DEMO_DB="${DEMO_DB:-site_yonetim_demo}"
case "$DEMO_DB" in
  site_yonetim_demo | site_yonetim_demo_masaustu | site_yonetim_demo_gece) ;;
  *)
    echo "Reddedildi: '${DEMO_DB}' izin verilen demo veritabanlarından biri değil." >&2
    exit 2
    ;;
esac
DEMO_URL="postgres://site_yonetim_app@localhost:5432/${DEMO_DB}"
export DATABASE_URL="${DEMO_DATABASE_URL:-$DEMO_URL}"

# Önce sorgu kısmı atılır; yoksa "?x=/site_yonetim_demo" gibi bir ek denetimi yanıltabilir.
name="${DATABASE_URL%%\?*}"
name="${name##*/}"
if [[ "$name" != "$DEMO_DB" || "$DATABASE_URL" == *dbname=* ]]; then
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

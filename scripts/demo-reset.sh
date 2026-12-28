#!/usr/bin/env bash
# Yalnızca demo veritabanını siler, yeniden kurar ve sentetik veriyle doldurur.
# İkinci demo veritabanı için: DEMO_DB=site_yonetim_demo_masaustu scripts/demo-reset.sh
set -euo pipefail
cd "$(dirname "$0")/.."
export DEMO_DB="${DEMO_DB:-site_yonetim_demo}"
unset DEMO_DATABASE_URL     # silinen ve doldurulan veritabanı aynı olsun
scripts/demo.sh true        # izin verilmeyen ad burada reddedilir, hiçbir şey silinmez
dropdb --if-exists "$DEMO_DB"
createdb -O site_yonetim_app "$DEMO_DB"
scripts/demo.sh python manage.py migrate --verbosity 0
scripts/demo.sh python manage.py seed_showcase

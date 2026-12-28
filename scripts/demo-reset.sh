#!/usr/bin/env bash
# Yalnızca site_yonetim_demo veritabanını siler, yeniden kurar ve sentetik veriyle doldurur.
set -euo pipefail
cd "$(dirname "$0")/.."
dropdb --if-exists site_yonetim_demo
createdb -O site_yonetim_app site_yonetim_demo
scripts/demo.sh python manage.py migrate --verbosity 0
scripts/demo.sh python manage.py seed_showcase

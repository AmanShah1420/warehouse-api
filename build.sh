#!/usr/bin/env bash
# Hosted build: use an external persistent database and configured demo accounts.
set -euo pipefail
: "${DATABASE_URL:?Set DATABASE_URL to the hosted PostgreSQL connection string}"
: "${DJANGO_SECRET_KEY:?Set a private DJANGO_SECRET_KEY}"
: "${EVAL_ADMIN_PASSWORD:?Set a disposable hosted admin password}"
: "${EVAL_AUDITOR_PASSWORD:?Set a disposable hosted auditor password}"
: "${EVAL_TECHNICIAN_PASSWORD:?Set a disposable hosted technician password}"
case "$DATABASE_URL" in
  postgres://*|postgresql://*) ;;
  *) echo "Hosted builds require a persistent PostgreSQL DATABASE_URL." >&2; exit 1 ;;
esac
python -m pip install -r requirements.txt
python manage.py migrate --noinput
python manage.py seed_demo

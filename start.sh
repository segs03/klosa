#!/usr/bin/env bash
set -e

# Shows in the Render log at every start: confirms the SMS settings the server actually sees (no secrets).
python manage.py shell -c "import os; from django.conf import settings as s; print('SMS_BACKEND=%s SMS_LOG_FALLBACK=%s SMS_TEST_NUMBERS_set=%s' % (s.SMS_BACKEND, os.environ.get('SMS_LOG_FALLBACK'), bool(os.environ.get('SMS_TEST_NUMBERS'))), flush=True)" || true
python manage.py face_selfcheck || true

python manage.py collectstatic --no-input
python manage.py migrate --no-input
python manage.py seed_ledger
python manage.py setup_roles
python manage.py createcachetable || true
python manage.py createsuperuser --noinput || echo "admin not created (already exists, or DJANGO_SUPERUSER_* not set)"

exec gunicorn bank.wsgi --bind 0.0.0.0:${PORT:-10000} --workers 1 --threads 2 --timeout 90 --access-logfile -

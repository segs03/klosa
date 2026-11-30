#!/usr/bin/env bash
set -e
python manage.py collectstatic --no-input
python manage.py migrate --no-input
exec gunicorn bank.wsgi --bind 0.0.0.0:${PORT:-10000} --workers 1 --threads 2 --timeout 90 --access-logfile -

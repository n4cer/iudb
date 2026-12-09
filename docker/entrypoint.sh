#!/bin/sh
set -e
# Bring the database up to date (idempotent), then run the actual command.
python manage.py migrate --noinput
exec "$@"

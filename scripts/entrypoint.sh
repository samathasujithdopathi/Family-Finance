#!/usr/bin/env sh
set -eu

# Refresh hashed static assets on every web deployment so the shared staticfiles_data
# volume never retains stale assets from an earlier image build.
if [ "${1:-}" = "gunicorn" ]; then
  python manage.py collectstatic --noinput --clear
fi

exec "$@"

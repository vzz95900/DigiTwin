#!/bin/sh
set -e

echo "Applying database migrations..."
python manage.py migrate --noinput

echo "Collecting static files..."
python manage.py collectstatic --noinput

if [ "${DIGITWIN_SEED_DEMO_ON_START:-false}" = "true" ]; then
  echo "Ensuring demo dataset exists..."
  python manage.py seed_demo_data --days 120 --user demo || true
  python manage.py compute_insights --user demo || true
fi

exec gunicorn config.wsgi:application \
  --bind "0.0.0.0:${PORT:-8000}" \
  --workers "${GUNICORN_WORKERS:-2}" \
  --threads 4 \
  --timeout 60 \
  --access-logfile - \
  --error-logfile -

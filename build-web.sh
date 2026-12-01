#!/usr/bin/env bash
set -euo pipefail

# In production, django_site.settings defaults VOICE_INFERENCE_MODE to remote.
# Generation jobs are queued in PostgreSQL and claimed by users' local Agents.
python -m pip install -r requirements-web.txt
python manage.py check
python manage.py collectstatic --noinput
python manage.py migrate --noinput

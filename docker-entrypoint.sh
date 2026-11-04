#!/bin/sh
set -eu

# During a stack update the db service may restart alongside this one, so its
# hostname can be briefly unresolvable. Wait up to a minute instead of failing,
# which would pause the swarm rolling update.
python - <<'EOF'
import os
import time

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "QuestBoard.settings")
django.setup()

from django.db import connection
from django.db.utils import OperationalError

deadline = time.monotonic() + 60
while True:
    try:
        connection.ensure_connection()
        break
    except OperationalError as exc:
        if time.monotonic() > deadline:
            raise
        print(f"Waiting for the database: {exc}", flush=True)
        time.sleep(2)
EOF

python manage.py check --deploy --fail-level ERROR
python manage.py migrate --noinput
python manage.py collectstatic --noinput
python manage.py compress

exec "$@"

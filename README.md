# QuestBoard

QuestBoard is a lightweight Django scheduling app for tabletop RPG gatherings. It supports anonymous gathering polls with public participation links and private admin links, optional registered game-master accounts, Discord webhook notifications, email notifications, and Celery background jobs.

## Stack

- Python 3.12 managed with `uv`
- Django 6
- PostgreSQL via `POSTGRES_*` environment variables
- Celery with Redis
- HTMX, vanilla JavaScript, Bootstrap CSS
- Local static assets only, no CDN references in templates

## Local Setup

Create the database and Redis service however you prefer, then configure the app:

```bash
cp .env.example .env
uv sync
uv run python manage.py migrate
uv run python manage.py createsuperuser
uv run python manage.py runserver
```

For a quick SQLite-only smoke test:

```bash
USE_SQLITE=True uv run python manage.py test
```

## Background Jobs

Run a Celery worker:

```bash
uv run celery -A QuestBoard worker -l info
```

Run Celery beat for scheduled deadline and reminder processing:

```bash
uv run celery -A QuestBoard beat -l info
```

The configured periodic tasks are:

- `gatherings.tasks.process_registration_deadlines`
- `gatherings.tasks.send_due_reminders`

## Application Areas

- `base`: landing page, imprint, privacy policy
- `profiles`: custom `profiles.User`, profile editing, profile detail, anonymous gathering claiming
- `gatherings`: gathering polls, anonymous participation, admin/public hash URLs, notification services, Celery tasks

## Notes

- Production should set a real `SECRET_KEY`, `ALLOWED_HOSTS`, email backend, PostgreSQL settings, and Redis URL.
- The imprint and privacy templates are placeholders and must be replaced before public deployment.
- Discord webhook calls are isolated in `gatherings.services.NotificationService` so additional providers can be added without changing views.
- RPG catalog curation and the Wikimedia Attention Index are documented in [docs/rpg-catalog.md](docs/rpg-catalog.md).

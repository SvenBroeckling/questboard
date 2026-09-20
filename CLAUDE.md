# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Read AGENTS.md first

`AGENTS.md` is the authoritative rulebook for this repo (workflow invariants, frontend/image
conventions, i18n rules, Django conventions). It is checked in and loaded automatically. This file
only adds the big-picture architecture and the commands/gotchas that are not obvious from it.

Where the two differ, the code wins — `AGENTS.md` predates the `fellowships` and `rpgs` apps and
still describes `DATABASE_URL` as the only database configuration.

## Commands

Everything runs through `uv`. `USE_SQLITE=True` swaps in `db.sqlite3` and is the fast path for
view/form/service work; use PostgreSQL when touching database-specific behaviour.

```bash
uv sync
cp .env.example .env

USE_SQLITE=True uv run python manage.py check
USE_SQLITE=True uv run python manage.py makemigrations --check --dry-run
USE_SQLITE=True uv run python manage.py test

# single app / class / method
USE_SQLITE=True uv run python manage.py test gatherings
USE_SQLITE=True uv run python manage.py test gatherings.tests.GatheringWorkflowTests
USE_SQLITE=True uv run python manage.py test profiles.test_rpg_preferences.SomeTests.test_x

# sandboxes where the autoreloader or socket binding fails
USE_SQLITE=True uv run python manage.py runserver 127.0.0.1:8000 --noreload

uv run celery -A QuestBoard worker -l info
uv run celery -A QuestBoard beat -l info
uv run python manage.py refresh_rpg_popularity   # see docs/rpg-catalog.md for flags
```

There is no linter or formatter configured, and CI (`.forgejo/workflows/publish-image.yml`) only
builds and pushes the container image on `main` — it never runs the test suite. Verification is
entirely local, so run the three checks above yourself.

### Test suite is currently blocked

`manage.py test` fails during test-database creation, before any test runs:
`fellowships/migrations/0008_import_pen_and_paperless_2026_availability.py` is a one-off production
data import that does `Fellowship.objects.get(pk=1, name="Pen&Paperless")` and raises
`DoesNotExist` on an empty database. Any work that needs a green suite has to deal with that
migration first (make the import a no-op when the fellowship or the users are absent). Migrations
must not be removed — see `AGENTS.md`.

## Architecture

Five first-party apps plus the `QuestBoard/` project package (settings, URLs, Celery app). Django 6,
class-based views, server-rendered templates, HTMX + a single vanilla JS file.

- **`gatherings`** — the core domain. `Gathering` is reachable by two unguessable
  `secrets.token_urlsafe(32)` hashes: `public_hash` (participation) and `admin_hash` (administration).
  There is no permission model on those URLs; the hash *is* the capability.
- **`fellowships`** — persistent groups layered on top. Memberships (admin/GM/player/visitor),
  a shared availability calendar, access requests, invitations, and a `FellowshipActivity` event log
  that feeds the landing page and profile activity stream.
- **`profiles`** — custom `AUTH_USER_MODEL = "profiles.User"`, profile pages, email change with a
  signed token, RPG preferences/suggestions, and the invitation-aware django-registration subclasses
  in `profiles/registration.py`.
- **`rpgs`** — curated RPG system catalog (family/edition tree) and the Wikimedia Attention Index.
  Read `docs/rpg-catalog.md` before touching curation, scoring, or the seed migrations.
- **`base`** — landing page, imprint, privacy. `LandingView` assembles the authenticated dashboard
  from all four other apps, so it is the place that breaks when a cross-app query changes.

### Cross-cutting mechanics worth knowing

- **Three gathering shapes.** A gathering is a *scheduling poll* (`status=scheduling`, with
  `SchedulingDateSuggestion` rows that participants vote on via `SchedulingDateSelection`), a
  *fixed-date* gathering (`gathering_day` set, `is_fixed_date`), or an open gathering without a date.
  `gathering_date` is a property pair over the separate `gathering_day`/`gathering_time` columns —
  write through it, do not set the columns ad hoc.
- **Anonymous identity is two-headed.** `Participation` is unique per gathering on nickname, on
  `user` (when set), and on `session_key` (when non-empty). Anonymous gathering ownership lives in
  `request.session["claimable_gathering_ids"]` and is transferred by
  `Gathering.claim_for_user()`, triggered by an explicit POST to the profile detail view.
- **All outbound messaging goes through `gatherings.services.notification_service`** (a module-level
  singleton). `notify()` records a `NotificationEvent`, fans out to per-participant email and to
  Discord, and mirrors the event into the fellowship activity log. `ONE_SHOT_EVENTS` dedupes by
  querying prior `NotificationEvent` rows, so notification idempotency is stored in the database,
  not in task state. iCalendar generation (`build_gathering_ical`) is shared between the download
  view and the iTIP `REQUEST`/`CANCEL` mail attachments.
- **Celery tasks claim work with conditional `UPDATE`s** (`.filter(...).update(...)` returning a
  row count) before notifying, so a concurrent beat run cannot double-send. Keep that pattern when
  adding periodic work. Beat schedule lives in `QuestBoard/settings.py`.
- **Templates are mid-migration.** `AGENTS.md` mandates app-owned templates under
  `<app>/templates/<app>/`, but today only `base` and `profiles` follow it; `gatherings` and
  `fellowships` templates still sit in the project-level `templates/`. New templates should follow
  the rule; moving existing ones is a deliberate change, not a drive-by.

## Configuration

Settings read `.env` via `environs`. The database is configured from `POSTGRES_HOST`/`POSTGRES_PORT`/
`POSTGRES_DB`/`POSTGRES_USER`/`POSTGRES_PASSWORD` (assembled into a URL); an explicit `DATABASE_URL`
overrides that, and `USE_SQLITE=True` overrides both. `.env.example` is the complete list of
supported variables.

`django-compressor` runs offline whenever `DEBUG` is false, and WhiteNoise switches to the manifest
static storage — so a production-like run needs `collectstatic` *and* `compress`, which is exactly
what `docker-entrypoint.sh` does alongside `migrate`.

## Conventions not covered by AGENTS.md

- Commit subjects are short sentence-case descriptions ("Added fellowship cards to the start page").
  No conventional-commit prefixes.
- Tests are Django `TestCase` in per-app `tests.py`, with focused extra modules where one file got
  too big (`profiles/test_rpg_preferences.py`, `profiles/test_rpg_profile_ui.py`). Use
  `@override_settings(EMAIL_BACKEND=...locmem...)` for mail assertions and
  `@override_settings(CELERY_TASK_ALWAYS_EAGER=True)` or direct task calls instead of a broker.
- `static/js/questboard.js` is one delegated-listener file covering theme toggle, copy buttons, the
  RPG combobox, and the fellowship calendar. Add behaviour there rather than creating new scripts.

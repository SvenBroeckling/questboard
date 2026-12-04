# AGENTS.md

Guidance for coding agents working on QuestBoard.

## Project Summary

QuestBoard is a lightweight Django app for scheduling tabletop RPG gatherings. It provides Doodle-like anonymous polls tailored for RPG groups:

- Anonymous game masters can create gatherings.
- Each gathering has a public participation URL and a private admin URL.
- Participants join anonymously with a nickname and optional email.
- Registered users can configure profile/notification settings and claim anonymous gatherings created in the same browser session.
- Notifications support email and Discord webhooks through an extensible service layer.
- Celery handles deadline processing and reminders.
- Fellowships group registered users into persistent circles with a shared availability calendar, invitations, access requests, and an activity log.
- A curated RPG system catalog backs game-system selection and profile preferences.

## Stack

- Python 3.12
- Django 6
- PostgreSQL for normal development/production, configured from the `POSTGRES_*` variables (an explicit `DATABASE_URL` overrides them)
- SQLite with `USE_SQLITE=True` for local test runs and quick smoke tests
- Celery with Redis
- HTMX
- Vanilla JavaScript
- Bootstrap CSS
- `django-registration`
- `django-bootstrap5`
- `django-htmx`
- `sorl-thumbnail` for uploaded media thumbnails
- `django-compressor` for CSS/JS bundling
- `django-extensions` for management commands
- WhiteNoise for static files
- `uv` for dependency and command management

Do not introduce CDN dependencies. Frontend vendor files live under `static/vendor/`.

## Repository Layout

- `QuestBoard/`: Django project package and Celery app.
- `base/`: landing page, imprint, privacy policy. `LandingView` assembles the signed-in dashboard from every other app.
- `gatherings/`: gathering models, forms, views, notification service, Celery tasks.
- `profiles/`: custom user model, profile detail, profile editing, gathering claiming, invitation-aware registration, RPG preferences and suggestions.
- `fellowships/`: Fellowship groups, memberships, availability calendar, access requests, invitations, activity log.
- `mail_queue/`: the outbound mail queue (`Email`/`Attachment` rows, the `send_email` Celery task, `queue_mail()`) and every mail template.
- `rpgs/`: curated RPG system catalog and the Wikimedia Attention Index refresh.
- `templates/`: project-level templates.
- `static/`: local CSS, JS, image assets, and vendor frontend assets.
- `locale/`: gettext catalogs for project translations.
- `media/`: uploaded media root; keep only `.gitkeep` committed.
- `docs/`: long-form documentation; `docs/rpg-catalog.md` governs RPG catalog curation and scoring.
- `contrib/`: deployment helpers such as the nginx media configuration.
- `.forgejo/workflows/`: CI. It only builds and publishes the container image on `main` and never runs the test suite.
- `.env.example`: environment variable template.

## Important Models

- `profiles.User`: custom auth model. Always keep `AUTH_USER_MODEL = "profiles.User"`.
- `profiles.UserRPGPreference` / `profiles.RPGSystemSuggestion`: per-user system preferences and the moderated suggestion queue.
- `gatherings.Gathering`: secure public/admin hashes, optional creator, optional Fellowship, gathering metadata, Discord webhook, status.
- `gatherings.Participation`: anonymous nickname, optional email, notification opt-in, optional user, optional session key.
- `gatherings.SchedulingDateSuggestion` / `gatherings.SchedulingDateSelection`: the date poll of a `scheduling` gathering and the participants' votes.
- `gatherings.NotificationEvent`: audit trail for notification events, and the deduplication record for one-shot events.
- `fellowships.Fellowship`: named group with a permanent slug, optional image, public flag, and optional closure.
- `fellowships.FellowshipMembership`: admin/GM/player/visitor role of a user in one Fellowship.
- `fellowships.FellowshipAvailability`: one member's all-day availability on one date.
- `fellowships.FellowshipInvitation`: email or share-link invitation with token, expiry, and pending registration user.
- `fellowships.FellowshipActivity`: Fellowship event log shown on the landing page and profile activity stream.
- `rpgs.RPGSystem`: curated family/edition catalog row carrying the popularity index and its evidence status.

Never add migrations that assume Django's default `auth.User`.

## Core Workflows

Gathering shapes:

- A gathering is either a date poll (`status=scheduling`, with `SchedulingDateSuggestion` rows), a fixed-date gathering (`gathering_day` set, `is_fixed_date`), or an open gathering without a date.
- Date and time are stored in the separate `gathering_day` and `gathering_time` columns. Read and write them through the `gathering_date` property, which combines them into an aware datetime; `starts_at` is the read-only equivalent.
- `Gathering.discard_scheduling_dates()` drops the poll and its votes when a scheduling gathering becomes a normal one.

Anonymous gathering creation:

- `GatheringCreateView` saves creator only when authenticated.
- Anonymous gathering IDs are stored in `request.session["claimable_gathering_ids"]`.
- `Gathering.remember_in_session()` and `Gathering.claim_for_user()` own this behavior.
- Claiming happens on an explicit POST to `profiles:detail`, not automatically at sign-in.

Participation:

- Public URL uses `public_hash`.
- Participants provide `nickname`, optional `email`, and `notifications_enabled`.
- Email is required only when notifications are enabled.
- Nicknames are unique per gathering. A signed-in user and an anonymous browser session are each also unique per gathering, enforced by partial constraints on `user` and `session_key`.
- `ParticipateView.get_current_participation()` resolves the visitor through the logged-in user first and the session key second. Keep both paths when changing participation lookup.

Administration:

- Admin URL uses `admin_hash`.
- Treat admin hash as a private capability URL.
- Do not expose admin hash in public views beyond the creation confirmation/admin pages.

Fellowships:

- `Fellowship.create_for_user()` creates the group and its admin membership in one transaction. Use it instead of creating the membership separately.
- Slugs are permanent public identifiers. `Fellowship.save()` refuses to change an existing slug.
- Record every membership, invitation, and gathering change with `Fellowship.record_activity()` so the activity stream stays complete.
- The calendar shows all-day member availability. `FellowshipAvailabilityToggleView` is a JSON endpoint that toggles one date and returns the new count; `FixedFellowshipGatheringCreateView` turns a calendar day into a confirmed fixed-date gathering.
- The calendar and availability endpoints raise `Http404` for non-members. A non-member opening a private Fellowship detail page gets `fellowships/fellowship_private.html` with the access request flow instead.

Fellowship invitations:

- Anonymous visitors opening an email or share-link invitation are sent to django-registration with the invitation token preserved.
- The registration page must identify the invited Fellowship. Email invitations must bind registration to the recipient email address; share links may be used with any new account email.
- `profiles.registration.InvitationRegistrationView` records the inactive registration user on `FellowshipInvitation.registration_user` until activation.
- `profiles.registration.InvitationActivationView` accepts the pending invitation, logs the user in, and redirects to the Fellowship after successful activation. Keep this pending invitation behavior intact when changing registration or activation URLs.
- Existing account holders can sign in from the invitation registration page and return to the normal invitation acceptance page.

Notifications:

- Use the module-level `gatherings.services.notification_service` singleton; construct `NotificationService` directly only in tests.
- `notify()` records a `NotificationEvent`, sends participant email, posts to Discord, and mirrors the event into the Fellowship activity log. Route new events through it rather than sending mail from a view.
- Events in `ONE_SHOT_EVENTS` are deduplicated by querying earlier `NotificationEvent` rows, so notification idempotency lives in the database, not in task or view state.
- Discord posting is isolated in `_post_discord()`.
- Participant email delivery goes through `queue_mail()` in `NotificationService._notify_participants()`. Each notified participant receives an individual email; never put multiple participants in `To:`/`Cc:`. Calendar attachments list only that recipient as attendee.
- Confirmed and reminder emails for confirmed fixed-date gatherings attach an iTIP `METHOD:REQUEST` calendar part; cancellation emails attach `METHOD:CANCEL`, so mail clients offer to save or remove the event. Both reuse the calendar download's `UID` (`gathering-<pk>@questboard`).
- Switching a fixed-date gathering to Confirmed or Cancelled on the admin page (`save_status`) calls `notification_service.notify()`, so participants get the same mail, calendar attachment, and Discord notification as the automatic paths. `previous_status` must be captured before form validation, which mutates the instance.
- `gatherings.services.build_gathering_ical()` renders the iCalendar data shared by email attachments and the calendar download view.
- Add future providers by extending the service layer, not by adding provider logic directly to views.

Mail:

- Every outbound mail goes through `mail_queue.mails.queue_mail(name, to, context=..., recipient=..., user=...)`, one call per address. Only Django's error logging (`AdminEmailHandler`) sends directly; the gathering admin alerts use `queue_rendered_mail()`. Never build `EmailMultiAlternatives` or call `send_mail()` in app code.
- A mail named `<name>` is `mail_queue/templates/mail_queue/subject/<name>.txt` (optional when the caller passes `subject=`), `text/<name>.txt` and `html/<name>.html`, which extends `mail_queue/html/base.html`. Password reset goes through `profiles.forms.QuestBoardPasswordResetForm.send_mail()`.
- `mail_context()` adds `LANGUAGE_CODE`, `base_url`, `logo_url`, `recipient`, `user` and `avatar_url` to every mail; image and link URLs in mails must be absolute and come from there.
- `queue_mail()` stores an `Email` row and queues it after the surrounding transaction commits; the `send_email` task sends it, records failures in `last_result` and retries five times. Attachments are stored in the database (`MailAttachment`, `inline=True` for iTIP parts), so web and worker need no shared media.
- With `DEBUG_EMAIL` (default: `DEBUG`) every mail goes only to `DEBUG_EMAIL_RECIPIENT`; without a recipient nothing is sent. With `MAIL_QUEUE_SEND_IMMEDIATELY` (default: `DEBUG`) mails are sent inside the request, so development needs no Celery worker. The test runner forces immediate sending and switches the redirect off.
- The daily beat task `purge_old_emails` deletes sent mails after `MAIL_QUEUE_KEEP_SENT_DAYS` (30) and unsent ones after `MAIL_QUEUE_KEEP_UNSENT_DAYS` (90). The privacy page states both numbers, so change them only together with that text in mind.
- Redis has no persistent volume, so a queued `send_email` task can get lost. The beat task `requeue_stale_emails` (every 10 minutes) queues an unsent mail again once its queue time, eta and last try all lie more than `MAIL_QUEUE_REQUEUE_AFTER_MINUTES` (15) back. It skips mails last queued more than a day ago and mails whose `send_email` used up its five retries (`gave_up_at`, so a permanently rejected mail is not tried again and again), and stops after `MAIL_QUEUE_MAX_REQUEUES` (3) re-queues; "Queue again" in the admin resets both. Each row is claimed with a conditional `UPDATE`.

Background jobs:

- `gatherings.tasks.process_registration_deadlines`
- `gatherings.tasks.send_due_reminders`
- Beat schedule is configured in `QuestBoard/settings.py`.
- Both tasks claim each gathering with a conditional `.filter(...).update(...)` and only notify when that update reports a changed row, so concurrent beat runs cannot send twice. Keep this pattern when adding periodic work.

RPG catalog:

- `rpgs.RPGSystem` rows are curated. Read `docs/rpg-catalog.md` before changing curation, the family/edition shape, the Attention Index, or the seed migrations.
- Refresh popularity scores with `uv run python manage.py refresh_rpg_popularity`; the command documents its own flags in `docs/rpg-catalog.md`.
- User-submitted systems arrive as inactive drafts through `profiles.services.create_private_rpg_suggestion()` and are only visible to their submitter until a reviewer accepts them.

## Setup Commands

Install/sync dependencies:

```bash
uv sync
```

Configure environment:

```bash
cp .env.example .env
```

Run with PostgreSQL:

```bash
uv run python manage.py migrate
uv run python manage.py runserver
```

Quick SQLite smoke-test mode:

```bash
USE_SQLITE=True uv run python manage.py migrate
USE_SQLITE=True uv run python manage.py runserver
```

In restricted sandboxes, Django's file watcher or socket binding may fail. Use:

```bash
USE_SQLITE=True uv run python manage.py runserver 127.0.0.1:8000 --noreload
```

## Checks and Tests

Quick verification on SQLite, the default:

```bash
USE_SQLITE=True uv run python manage.py check
USE_SQLITE=True uv run python manage.py makemigrations --check --dry-run
USE_SQLITE=True uv run python manage.py test
uv run ruff check .
uv run ruff format .
```

PostgreSQL-backed verification:

```bash
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py test
```

Narrow a run to one app, module, class, or method:

```bash
USE_SQLITE=True uv run python manage.py test gatherings
USE_SQLITE=True uv run python manage.py test gatherings.tests.test_gatherings.GatheringWorkflowTests
USE_SQLITE=True uv run python manage.py test profiles.tests.test_rpg_preferences.RPGPreferenceModelTests
```

Run `ruff check`, `ruff format` and `makemigrations --check --dry-run` locally before committing; CI runs none of them, nor the tests.

### Writing Tests

Tests use Django's test runner. An app with one test module keeps it in `<app>/tests.py`. Once an app needs more, they go into an `<app>/tests/` package (`__init__.py`, `test_<topic>.py` modules, shared helpers in `tests/utils.py`, as in `base/tests/` and `profiles/tests/`) instead of `test_*.py` files next to the app code.

Name test methods `test_<expected_behavior>` and use Django `TestCase` (`SimpleTestCase` when no database is needed) or the closest existing local pattern. Use `@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")` when asserting on sent mail.

Keep the suite small. Every task touches tests, so it grows with each feature unless tests are extended and removed as often as they are added:

- Before writing a test, find the closest existing one. Extend it, or add the new variant to it with `subTest`, instead of adding a test per variant.
- Add a new test only for behaviour no existing test covers: a permission, a scoping rule (fellowship membership roles, the `public_hash`/`admin_hash` capability of a gathering, participation identity by user, session key and nickname), model or queryset logic, a notification or Celery task outcome, or the bug a fix addresses. Test permissions and scoping where they are implemented (querysets and model methods such as `FellowshipInvitation.can_be_accepted_by()`, `FellowshipMembership.is_admin`, `Gathering.claim_for_user()`, `profiles.views.visible_rpg_systems()`), not again through every view that uses them.
- Do not write tests that render a view and only check that a word or a markup snippet appears in the response. One render test per page is enough; assert on `response.context`, the database, the sent mail or the JSON payload instead of HTML fragments.
- Delete or rewrite the tests your change makes obsolete in the same change.
- Do not write tests for migrations: no `MigrationExecutor`, no importing migration modules, no schema round trips. Validate a new or changed migration on the local development database instead: run `uv run python manage.py migrate`, check the data it changed (`uv run python manage.py shell` or the running app), and for a reversible data migration migrate back to the previous migration and forward again. An agent working next to others uses its own copy of the development database instead of migrating the shared one: on PostgreSQL `createdb -T <dev db> <dev db>_<agent>` (which needs no open connections to `<dev db>`) with `POSTGRES_DB` set to the copy; on SQLite a copy of the development `db.sqlite3` in its own checkout (the path is fixed to the project root).

While working, run only the tests of the apps you touched. Run the full suite once, before committing.

Tests run on SQLite (`USE_SQLITE=True`) by default. Use PostgreSQL (the configured `POSTGRES_*` variables) when changing database-specific behaviour and for the final full run. The test database has all migrations applied, but tests must not rely on data created by data migrations (such as the `rpgs` seed catalog); create what they need in `setUpTestData`.

## Celery Commands

Worker:

```bash
uv run celery -A QuestBoard worker -l info
```

Beat:

```bash
uv run celery -A QuestBoard beat -l info
```

For tests that touch tasks, prefer `CELERY_TASK_ALWAYS_EAGER=True` or direct task function calls unless broker behavior is the subject under test.

## Environment Variables

Relevant settings:

- `DEBUG`
- `SECRET_KEY`
- `ALLOWED_HOSTS`
- `SITE_URL`, `CSRF_TRUSTED_ORIGINS`, `USE_X_FORWARDED_PROTO`
- `ADMINS`, `SERVER_EMAIL`
- `LOG_LEVEL`
- `TIME_ZONE`
- `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`
- `DATABASE_URL` (overrides the assembled `POSTGRES_*` URL)
- `USE_SQLITE` (overrides both)
- `CELERY_BROKER_URL`
- `CELERY_RESULT_BACKEND`
- `CELERY_TASK_ALWAYS_EAGER`
- `DEFAULT_FROM_EMAIL`
- `DEBUG_EMAIL`, `DEBUG_EMAIL_RECIPIENT`, `MAIL_QUEUE_SEND_IMMEDIATELY`
- `MAIL_QUEUE_KEEP_SENT_DAYS`, `MAIL_QUEUE_KEEP_UNSENT_DAYS`
- `MAIL_QUEUE_REQUEUE_AFTER_MINUTES`, `MAIL_QUEUE_MAX_REQUEUES`
- `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `EMAIL_TIMEOUT`
- `REGISTRATION_OPEN`
- `ACCOUNT_ACTIVATION_DAYS`
- `RPG_CATALOG_WIKIMEDIA_USER_AGENT`

`.env.example` is the complete list. Keep it in sync when adding a setting.

Do not commit real secrets, production webhooks, or `.env`.

## Frontend Rules

- Server-rendered Django templates are the default.
- Prefer app-owned templates under `<app>/templates/<app>/`; reserve `templates/` for project-wide layouts, shared includes, and genuinely cross-app templates.
- Only `base/` and `profiles/` follow this today. The `gatherings` and `fellowships` templates still live in the project-level `templates/`. New templates follow the rule; relocating existing ones is a deliberate change, not a drive-by edit.
- Keep template fragments in the owning app's `partials/` directory and include them with their app namespace, for example `profiles/partials/dashboard_account_settings.html`.
- Keep full-page templates focused on page structure and delegate substantial dashboard or repeated sections to named partials.
- Use HTMX where it avoids custom JavaScript.
- Use vanilla JavaScript only when HTMX is insufficient.
- `static/js/questboard.js` is the single script, built from delegated listeners (theme toggle, `data-autosubmit`, copy buttons, vote rows, RPG combobox, Fellowship calendar). Extend it instead of adding new script files. HTMX requests carry the CSRF token through `hx-headers` on `<body>`.
- Keep Bootstrap and HTMX local under `static/vendor/`.
- Keep the fantasy feel subtle and usable; avoid heavy decorative UI that harms mobile layout.
- CSS is split by area and bundled into one request by django-compressor in `templates/base.html`: `static/css/questboard.css` (fonts, tokens, Bootstrap mapping, shared components), `gatherings.css`, `fellowships.css`, `profiles.css` (landing, profiles, auth, legal). Page-specific rules go into the area file; shared components into `questboard.css`.

### Design System

- Use the tokens (`--qb-*` custom properties in `questboard.css`), never raw colours. Light and dark come from Bootstrap's `data-bs-theme` on `<html>`; tokens switch with it, so new rules need no dark-mode override.
- Type: Atkinson Hyperlegible Next for UI and body, Bitter for headings and date figures, both self-hosted under `static/vendor/fonts/` (OFL). Sentence case everywhere, no uppercase eyebrows or labels.
- Four button kinds: `btn-primary` (one per view), `btn-outline-secondary`, `btn-quiet`, and `btn-outline-danger`/`btn-danger` only inside a danger section and its modal. Do not use `btn-warning`, `btn-dark`, `btn-outline-dark`, `btn-light` or `btn-outline-primary` in new markup.
- Forms put labels above fields: `{% bootstrap_form form %}` / `{% bootstrap_field field %}` without `layout="floating"`.
- `docs/frontend-components.md` has markup examples for every shared include and component.
- Shared includes: `includes/page_header.html` (every page except the anonymous landing page), `includes/panel_header.html`, `includes/date_tile.html`, `includes/status_chip.html` (the only way to show a gathering status), `includes/vote_row.html`, `includes/empty_state.html`. Cards are `qb-panel`, linked lists are `qb-rows`/`qb-row`.
- The map image appears only on the anonymous landing page. No background patterns, gradients or shadows on cards and buttons; overlays (menus, popovers, modals, toasts) use `--qb-shadow-overlay`.
- The app bar holds the brand, the "New gathering" menu and the account menu; theme and language live in the footer (theme also in the account menu).

### Image Conventions

- All user avatars use `qb-avatar` and must be circular. Use `qb-avatar-md` or `qb-avatar-lg` only to change their size; retain `object-fit: cover` and square thumbnails.
- Users without an uploaded avatar get `static/img/default-avatar.svg` via `templates/includes/avatar.html`.
- Render gathering images with `templates/includes/gathering_image.html` (parameters: `gathering`, `thumbnail_size`, optional `image_class`, `image_size`; `image_size` is the displayed size and goes into `width`/`height`, also for uploaded images). It falls back to the generic d20 emblem `static/img/default-gathering.svg` when a gathering has no image. Keep Open Graph/Twitter metadata and Discord embeds gated on a real uploaded image; SVGs are not supported there.
- Gathering and Fellowship images are square, cropped thumbnails with rounded corners. Use entity image classes such as `qb-page-header-media` or `qb-row-media`; never use them for a user avatar.
- Do not render uploaded Gathering or Fellowship images as hero backgrounds. Show them as compact square supporting media beside the page heading instead. Gathering images may still be used for Open Graph/Twitter metadata and Discord embeds.
- Use sorl thumbnails in templates for uploaded media. Avatar thumbnails should be square; Gathering and Fellowship thumbnail crops should also be square.

### Current UI Patterns

- The landing page has two faces. Guests get the map hero with an example poll, the date-poll steps and the public directories. Signed-in users get the one dashboard: gatherings waiting for an answer, their own upcoming and past gatherings, Fellowship activity, their Fellowships and the public directories without the Fellowships they already belong to. Hide each public directory when it has no entries.
- `/profile/` holds only identity, profile publishing, RPG preferences and account settings. Gathering and Fellowship lists belong on the dashboard.
- Fellowship management keeps email invitations, share-link creation, and invitation links together in the right column. Only active share links expose a copy control.
- Gathering administration includes a bottom danger zone. Permanent deletion must require explicit modal confirmation, remove the anonymous session claim reference, and redirect to the landing page.

## Internationalization

- Supported languages are English (`en-us`) and German (`de`) via `LANGUAGES` in `QuestBoard/settings.py`.
- `LocaleMiddleware` is enabled. Django should use an explicit selected language first, then the browser `Accept-Language` header, then `LANGUAGE_CODE`.
- The language switch in `templates/base.html` posts to Django's built-in `set_language` view under `/i18n/` and redirects back to the current page.
- Translation catalogs live under `locale/`; German messages are in `locale/de/LC_MESSAGES/django.po`.
- Mark Python user-facing strings with `gettext_lazy`, `gettext`, or `ngettext` as appropriate.
- Add `{% load i18n %}` and use `{% translate %}` / `{% blocktranslate %}` for template text, including email templates.
- Keep brand names such as `QuestBoard` untranslated unless the surrounding sentence needs translation.
- After adding or changing translatable strings, run:

```bash
USE_SQLITE=True uv run python manage.py makemessages -l de
```

- fill `msgstr` values and compile catalogs:

```bash
USE_SQLITE=True uv run python manage.py compilemessages
```

## Django Conventions

- Use class-based generic views where practical.
- Keep business logic in models/services/tasks, not templates.
- Add model validation when enforcing domain rules.
- Cover workflow changes (anonymous creation, claiming, participation, deadline processing) by extending the closest existing test, following "Writing Tests" under "Checks and Tests".
- Generate migrations after model changes and verify with `makemigrations --check --dry-run`.
- Do not remove existing migrations.
- Commit subjects are short sentence-case descriptions such as "Added fellowship cards to the start page". Do not use conventional-commit prefixes.

## Production Notes

Before public deployment:

- Replace placeholder imprint and privacy policy templates.
- Set a real `SECRET_KEY`.
- Set production `ALLOWED_HOSTS`.
- Configure a real email backend, set `DEBUG_EMAIL=False` and `MAIL_QUEUE_SEND_IMMEDIATELY=False`, and run the Celery worker, which sends the queued mail.
- Configure PostgreSQL and Redis.
- Run `collectstatic` and `compress`. `COMPRESS_OFFLINE` is enabled whenever `DEBUG` is false and WhiteNoise switches to manifest static storage, so both steps are required. `docker-entrypoint.sh` already runs `migrate`, `collectstatic`, and `compress`.
- Review Discord webhook storage and access controls.

## Known Local Artifacts

Ignored local artifacts include:

- `.venv/`
- `__pycache__/`
- `db.sqlite3`
- `.env`
- `staticfiles/`
- uploaded `media/*` except `media/.gitkeep`

# Frontend components

Reference for the shared UI pieces: markup examples for the includes in `templates/includes/` and the
component classes in `static/css/questboard.css`. `AGENTS.md` ("Frontend Rules", "Design System") has the
rules; this file shows how to use them.

## Files

| File | Content |
|---|---|
| `static/css/questboard.css` | fonts, tokens, Bootstrap mapping, shared components, a marked legacy bridge (section 6) |
| `static/css/gatherings.css` | gathering pages |
| `static/css/fellowships.css` | fellowship pages, calendar |
| `static/css/profiles.css` | landing page, profiles, RPG preferences, auth, legal |
| `static/js/questboard.js` | the one script; the hooks below already exist |
| `templates/includes/*` | shared includes; use them, do not fork them |

All four CSS files are bundled by `{% compress css %}` in `base.html`, so page work only touches its own file.

## Rules of thumb

- Colours only through tokens: `--qb-surface-0/1/2`, `--qb-ink`, `--qb-ink-muted`, `--qb-line`, `--qb-line-strong`,
  `--qb-hover`, `--qb-felt` (+`--qb-on-felt`), `--qb-ember` (primary action only), `--qb-moss` (+`-tint`, yes/available),
  `--qb-gold` (fills only) / `--qb-gold-ink` (text) / `--qb-gold-tint`, `--qb-danger`, `--qb-link`, `--qb-focus`.
  Dark mode is automatic (`data-bs-theme`); never write `[data-theme="dark"]` rules.
- Spacing `--qb-space-1..8` (4, 8, 12, 16, 24, 32, 48, 64 px). Radii `--qb-radius-control` 6 / `-media` 8 / `-card` 12 / `-pill`.
- Type: headings use Bitter automatically (`h1-h4`, `.h1-.h4`). `h5/h6` are UI font. No `text-uppercase`, no eyebrow
  kickers, no `display-*` outside the anonymous landing hero.
- Buttons: `btn-primary` (one per view), `btn-outline-secondary`, `btn-quiet`, `btn-outline-danger` / `btn-danger`
  (danger section + its modal only). Sizes `btn-sm` for panel header actions.
- Forms: labels above fields. `{% bootstrap_form form %}` / `{% bootstrap_field f %}` **without** `layout="floating"`.
  Wrap fields in `<div class="qb-form">` (grid with even gaps) and end with `<div class="qb-form-actions">`.
- Page body: `<div class="container qb-page">`. Vertical stacks of panels: `<div class="qb-stack">`.
  Single-column forms: add `qb-narrow` (max 40rem, centred).
- Delete legacy classes from templates you touch: `qb-hero`, `qb-page-hero`, `qb-simple-hero`, `qb-form-hero`,
  `qb-form-panel`, `qb-kicker`, `qb-page-heading*`, `qb-section-head*`, `qb-session-*`, `qb-gathering-card*`,
  `qb-card`, `qb-table-scene`, `qb-dice*`, `qb-stat-grid`, `badge text-bg-*` for statuses, `btn-warning`, `btn-dark`,
  `btn-outline-dark`, `btn-light`, `btn-outline-light`, `btn-outline-primary`. Drop a legacy-bridge block in
  `questboard.css` section 6 once no template uses its classes any more.

## Page header

Every page except the anonymous landing page. Goes into `{% block hero %}`.

```django
{% block hero %}
  {% include "includes/page_header.html" with title=gathering.session_name gathering=gathering status=gathering.status status_label=gathering.get_status_display meta=meta_line back_url=gathering.fellowship.get_absolute_url back_label=gathering.fellowship.name action_url=gathering.admin_url action_label=_("Edit gathering") %}
{% endblock %}
```

Parameters: `title` (req.), `lead`, `meta`, `back_url`+`back_label`, `status`(+`status_label`), one media of
`gathering` | `image` (ImageField, e.g. `fellowship.image`) | `date` (+`time`, `date_state`), `action_url`+`action_label`
(primary), `secondary_url`+`secondary_label`, `heading_id`. Build `meta` in the view or with `{% blocktranslate asvar %}`;
join facts with commas, not middle dots.

When you need more (forms or several buttons in the header), write the markup directly:

```html
<header class="qb-page-header">
  <div class="container qb-page-header-inner">
    <img class="qb-page-header-media" src="…" width="80" height="80" alt="">   <!-- or a date tile with tile_class="qb-page-header-media" -->
    <div class="qb-page-header-body">
      <a class="qb-page-header-back" href="…">Die Grauen Wanderer</a>
      <h1>One-shot: Dead Planet</h1>
      <p class="qb-page-header-meta">{% include "includes/status_chip.html" with status="scheduling" %}<span>Mothership, Mara</span></p>
      <p class="qb-page-header-lead">…</p>
    </div>
    <div class="qb-page-header-actions">
      <a class="btn btn-outline-secondary" href="…">…</a>
      <form method="post">…<button class="btn btn-primary">…</button></form>
    </div>
  </div>
</header>
```

## Panel (card) and panel header

```django
<section class="qb-panel" aria-labelledby="members-heading">
  {% translate "Members" as members_title %}
  {% include "includes/panel_header.html" with title=members_title heading_id="members-heading" subtitle=… action_url=… action_label=… %}
  …
</section>
```

`qb-panel--flush` removes the padding (for panels that are only a row list). `panel_header` options:
`heading_tag` (default `h2`), `heading_class` (default `qb-panel-title`).

## Row list

For gatherings, fellowships, members, activity. The whole row is the link; inside a `qb-panel` the list bleeds to the
panel edges automatically.

```django
<ul class="qb-rows">
  <li>
    <a class="qb-row" href="{{ gathering.public_url }}">
      {% include "includes/date_tile.html" with date=gathering.gathering_day time=gathering.gathering_time state=tile_state %}
      <span class="qb-row-body">
        <span class="qb-row-title">{{ gathering.session_name }}</span>
        <span class="qb-row-meta">{{ gathering.game_system }}, {{ seats_text }}</span>
      </span>
      <span class="qb-row-trail">{% include "includes/status_chip.html" with status=gathering.status label=gathering.get_status_display %}</span>
    </a>
  </li>
</ul>
```

Media options: a date tile (preferred for gatherings), an avatar (`includes/avatar.html` with `avatar_class=""`), or an
entity image with class `qb-row-media` (`includes/gathering_image.html … image_class="qb-row-media" thumbnail_size="96x96"`).
Without media add `qb-row--no-media` to the row. Non-link rows: use `<div class="qb-row">` (e.g. member rows with a
role select in `qb-row-trail`). On phones the trail moves under the body.

## Status chip

```django
{% include "includes/status_chip.html" with status=gathering.status label=gathering.get_status_display %}
{% include "includes/status_chip.html" with label=membership.get_membership_type_display %}   {# neutral #}
```

Fixed mapping: `scheduling` gold outline, `open` moss, `confirmed` felt solid, `cancelled` muted with strike-through,
anything else neutral. Classes if you need them raw: `qb-chip qb-chip--{scheduling|open|confirmed|cancelled|neutral}`.

## Date tile

```django
{% include "includes/date_tile.html" with date=suggestion.date time=suggestion.time %}
{% include "includes/date_tile.html" with date=gathering.gathering_day time=gathering.gathering_time size="lg" state="confirmed" %}
{% include "includes/date_tile.html" with date=None %}   {# open gathering without a date: "?" #}
```

`state`: `confirmed` (felt, the fixed or picked date), `selected` (moss tint), `past` (faded). `label_id` gives the
visually hidden full date ("Donnerstag, 10. Dezember 2026, 19:30") an id for `aria-labelledby`. `tile_class` adds classes.
Uses the active locale's `D`, `j`, `M`, `DATE_FORMAT`, `TIME_FORMAT`.

## Vote row (polls, yes-only)

Toggle mode, inside the participate form:

```django
<ul class="qb-votes">
  {% for row in vote_rows %}
    <li>{% include "includes/vote_row.html" with row_id=row.suggestion.pk date=row.suggestion.date time=row.suggestion.time count=row.count total=voter_count voters=row.names leading=row.is_leading input_name="date_suggestions" input_value=row.suggestion.pk checked=row.selected disabled=poll_closed %}</li>
  {% endfor %}
</ul>
<div class="qb-action-bar qb-action-bar--sticky">
  <button class="btn btn-primary" type="submit">{% translate "Save" %}</button>
</div>
```

The row is a `<label>` around a visually hidden checkbox (keyboard: Tab + Space). `questboard.js` updates the count and
the bar when the box changes, and the existing `[data-select-all-date-suggestions]` checkbox fires change events, so
counts follow "select all" too. `total` = number of people who voted at all (bar scale); omit to hide the bar.

Read-only mode: leave out `input_name` (results, emails previews). For the admin list with per-date buttons write the
markup directly and add actions:

```html
<li class="qb-vote-row">
  {% include "includes/date_tile.html" with date=s.date time=s.time %}
  <span class="qb-vote-body">
    <span class="qb-vote-count">3 / 4 …</span>
    <span class="qb-vote-bar" aria-hidden="true"><span class="qb-vote-bar-fill" style="--qb-vote-share: 75%"></span></span>
    <span class="qb-vote-voters">jonas, lea, tobi</span>
  </span>
  <span class="qb-vote-actions">
    <form method="post">… <button class="btn btn-sm btn-primary">…</button></form>
    <form method="post">… <button class="btn btn-sm btn-quiet">…</button></form>
  </span>
</li>
```

`qb-vote-row--leading` paints the bar gold (the date with the most votes).

## Empty state

```django
{% translate "No gatherings yet." as empty_text %}{% translate "Create gathering" as empty_action %}
{% include "includes/empty_state.html" with text=empty_text action_url=create_url action_label=empty_action %}
```

`center=True` for page-level empty states.

## Copy field (share links)

```html
<div class="qb-copy-field">
  <label class="form-label" for="public-link">{% translate "Public link" %}</label>
  <div class="input-group">
    <input id="public-link" class="form-control" value="{{ url }}" readonly>
    <button class="btn btn-outline-secondary" type="button" data-copy-target="public-link" data-copy-done-text="{% translate 'Copied' %}">{% translate "Copy" %}</button>
  </div>
</div>
```

## Action bar

`<div class="qb-action-bar">` lays out buttons in a row; add `qb-action-bar--sticky` to pin it to the bottom of the
screen on phones (use it as the last child of a `qb-panel`, it bleeds to the panel edges).

## Danger section

```html
<section class="qb-danger-section" aria-labelledby="delete-heading">
  <div>
    <h2 id="delete-heading">{% translate "Delete gathering" %}</h2>
    <p class="mb-0 text-muted">…</p>
  </div>
  <button class="btn btn-outline-danger" type="button" data-bs-toggle="modal" data-bs-target="#delete-modal">…</button>
</section>
```

Name the heading after the action ("Runde löschen", "Gemeinschaft schließen"), not "Gefahrenbereich".

## JS hooks (questboard.js, delegated, survive HTMX swaps)

| Hook | Effect |
|---|---|
| `data-theme-toggle` on a button | toggles light/dark, keeps `aria-pressed` in sync |
| `data-autosubmit` on a select/checkbox | submits its form on change (`requestSubmit`). Keep a `<noscript>` submit button. Good for role selects. |
| `data-copy-target="<input id>"` / `data-copy-value`, `data-copy-done-text` | copy to clipboard |
| `input[readonly]` | selects its text on focus |
| `data-vote-row` / `data-vote-toggle` / `data-vote-count` / `data-vote-bar` | live vote counts (set by `vote_row.html`) |
| `data-select-all-date-suggestions` | select-all for `name="date_suggestions"` checkboxes (existing) |
| `data-url-state`, `data-activity-pager`, calendar hooks, suggestion-row hooks | unchanged |
| `hx-headers` on `<body>` | every HTMX request sends `X-CSRFToken`; no per-element CSRF needed |

## Bootstrap notes

- Theme attribute is `data-bs-theme` on `<html>` (`data-theme` is still set for old selectors, do not add new ones).
- Modals, dropdowns (`qb-menu` class for the app style), popovers, list groups and alerts are themed via variables.
- `form-check-input:checked` is moss. Switches work in both themes.

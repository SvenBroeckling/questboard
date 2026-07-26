# RPG catalog and Wikimedia Attention Index

## Scope and curation

`rpgs.RPGSystem` is a curated catalog for identifying tabletop role-playing games. It is not a claim of completeness, quality, current sales, or community size. The initial catalog intentionally covers widely played games, independent and story games, old-school games, games originating outside English-language publishing, and older or uncommon games. Maintainers should prefer a missing field to an inferred identifier.

Catalog names, dates, publishers, language availability, and links are factual metadata written or selected for QuestBoard. Summaries are concise original descriptions; no publisher or encyclopedia prose and no artwork is imported. Official publisher pages are preferred for product metadata. Approved Wikipedia mappings are identity mappings only and must be manually reviewed before they contribute pageviews. Wikidata IDs must not be added without verifying that the item describes the game family or edition represented by the row.

Useful curation rules:

- Slugs are permanent public identifiers. Correct display names or aliases rather than changing a slug.
- `curated_rank` is a deterministic editorial fallback derived from the reviewed seed order, with editions placed immediately after their family. Lower values are more prominent. It is used only before Wikimedia scores exist or to break equal scores; it is not internet popularity, usage telemetry, or a substitute for the Attention Index.
- A **family** groups substantially compatible releases or the general game identity. It has no parent.
- Add an **edition** under a family when choosing it matters for rules compatibility, character creation, or gathering expectations. Do not create edition rows solely for a reprint or layout revision.
- An edition may use its own approved article evidence. With no evidence of its own it inherits the family's current published score, marked `inherited`.
- Set uncertain lifecycle metadata to `unknown`. Deactivation hides a row from default refreshes but does not delete it.
- Store an original language only when it is known. Translation status should cite an official source URL where practical.

Schema changes belong in a schema migration. Controlled genre/language additions and catalog changes should use deterministic data migrations so a fresh deployment receives the same catalog. The initial seed migrations deliberately use a retention-on-reverse policy: reversing `0002` or `0003` changes Django's seed migration state but does not physically delete catalog or reference rows that may be protected by user preferences or approved suggestions. Their forward operations are idempotent, so reapplying restores migration state without duplicate rows. Physical removal is a distinct cleanup operation that must first address dependent user references and receive separate review; ordinary migration rollback never performs that cleanup or silently deletes shared user data.

## User suggestions

Users submit a missing system against one profile preference category. Submission creates an inactive draft system and a matching private preference immediately. Only the submitter can search for or see that draft; its tag explains that it is awaiting review. Public profiles and other users never see inactive drafts.

Active staff members with the RPG-suggestion change permission receive an individual email when a draft is submitted. The landing page shows those reviewers a short **RPG systems to unlock** queue with admin links. Accept selected suggestions in the suggestion changelist to activate the draft. If an equivalent active system already exists, acceptance moves the still-selected preference to it instead. A removed draft preference remains removed. Rejected drafts are hidden from normal user searches and profile views.

Treat submitted names, notes, and reference URLs as untrusted input. The submitted URL is stored as a reference link on acceptance, not as an official publisher URL. Review identity, edition/family relationship, metadata, and source quality before accepting.

## Sources and licensing

Popularity uses official Wikimedia services:

- Wikimedia Pageviews API: 365 complete calendar days of `all-access`, human (`user`) views for each approved Wikipedia article mapping. A response is accepted only when it contains exactly one valid daily timestamp for every requested date; missing, duplicate, malformed, or out-of-window items make the refresh stale rather than publishable.
- Wikidata `wbgetentities`: the count of Wikipedia-language sitelinks on a verified Wikidata item. Commons and Wikispecies links are excluded.

Wikimedia's API terms, privacy policy, and attribution requirements apply. Wikimedia Analytics data is published as open data; Wikidata structured data is CC0. Wikipedia article text is generally CC BY-SA, but QuestBoard stores only reviewed article titles/page identifiers and does not copy article prose. See [Wikimedia API terms](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_API_Usage_Guidelines), [Wikimedia Analytics data](https://dumps.wikimedia.org/other/analytics/), and [Wikidata licensing](https://www.wikidata.org/wiki/Wikidata:Licensing). Re-check upstream terms before redistributing exported datasets.

## Wikimedia Attention Index v1

For an as-of date, let:

- `V` be the sum of 365-day human Wikipedia pageviews across all approved mappings.
- `W` be the verified Wikidata item's Wikipedia-language sitelink count.

The fixed 0–1000 score is:

```text
ROUND_HALF_UP(1000 * (
  0.85 * min(1, ln(1 + V) / ln(1 + 10,000,000))
  + 0.15 * min(1, ln(1 + W) / ln(1 + 100))
))
```

The implementation uses Python `Decimal`, including decimal logarithms and `ROUND_HALF_UP`. Caps prevent exceptionally visible games from expanding the range. A score measures Wikimedia attention, not current play, sales, quality, suitability, or the size of communities underrepresented on Wikipedia. Language and internet-access bias are material. Do not present it as a definitive popularity ranking.

Evidence states are:

- `complete`: both approved pageview mappings and verified Wikidata sitelinks succeeded;
- `partial`: only one evidence dimension is configured, and all configured requests succeeded;
- `inherited`: an edition had no evidence and copied its parent's current score;
- `none`: no evidence is configured and no parent score applies;
- `stale`: a configured provider response was incomplete; the prior published score was retained.

## Refreshing scores

Run after migrations, normally weekly or monthly and after reviewing mappings:

```bash
uv run python manage.py refresh_rpg_popularity
```

The default as-of date is two UTC calendar days before execution. This gives Wikimedia an additional day to finalize the last requested daily bucket. Useful options:

```bash
# One or more catalog slugs; inspect without writing
uv run python manage.py refresh_rpg_popularity \
  --system dungeons-and-dragons --system pathfinder \
  --as-of 2026-07-25 --dry-run

# Record snapshots but hold publication for review
uv run python manage.py refresh_rpg_popularity --no-publish

# Re-fetch and deterministically replace an existing same-date snapshot
uv run python manage.py refresh_rpg_popularity --force
```

`--request-delay` controls spacing between requests, and `--max-attempts` controls retries. Requests use explicit connect/read timeouts and the project-specific default User-Agent `QuestBoard RPG catalog/1.0 (Wikimedia API client)`, which makes no claim about a deployment URL. Operators should configure an accurate non-secret contact value in `.env` when available:

```dotenv
RPG_CATALOG_WIKIMEDIA_USER_AGENT=QuestBoard RPG catalog/1.0 (ops@example.org)
```

Do not put API keys, session tokens, webhook URLs, or other secrets in this setting; it is sent as an HTTP header to Wikimedia. Numeric and HTTP-date `Retry-After` values are supported. Provider-requested and exponential retry sleeps are capped at 60 seconds per attempt. Network failures, HTTP 429, and transient 5xx responses use bounded-attempt backoff; other 4xx responses are permanent failures and are not retried. `--fail-fast` stops at the first incomplete configured provider; without it, all selected systems are attempted and the command still exits nonzero if any provider failed.

Snapshots are unique by system and as-of date. Existing snapshots are skipped unless `--force` is given, making scheduled retries idempotent. `--dry-run` writes neither snapshots nor current scores. `--no-publish` writes snapshots but leaves current model fields untouched. On an incomplete configured response, a `stale` snapshot records the failure and the last good score; publication never replaces that score with a partial calculation. Operators can retry with `--force` after recovery.

### Offline responses

Tests and controlled replays can avoid live network access with `--offline-responses FILE`. The UTF-8 JSON format is:

```json
{
  "pageviews": {
    "en|Dungeons & Dragons": 1234567
  },
  "sitelinks": {
    "Q123": 42
  },
  "failures": {
    "pageviews": {
      "de|Example": "recorded provider timeout"
    },
    "sitelinks": {}
  }
}
```

Keys must exactly match approved mapping language/title pairs and configured Wikidata IDs. Missing required fixture entries are failures rather than implicit zeroes.

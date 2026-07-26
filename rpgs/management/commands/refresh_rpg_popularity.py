from datetime import date, timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Case, IntegerField, Prefetch, Value, When
from django.utils import timezone

from rpgs.models import PopularitySnapshot, RPGSystem, WikipediaArticleMapping
from rpgs.popularity import (
    OfflineWikimediaClient,
    ProviderError,
    WikimediaClient,
    collect_popularity,
)


def iso_date(value):
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CommandError("--as-of must be an ISO date (YYYY-MM-DD)") from exc


class Command(BaseCommand):
    help = "Refresh the Wikimedia Attention Index for RPG catalog systems."

    def add_arguments(self, parser):
        parser.add_argument("--system", action="append", dest="systems", metavar="SLUG")
        parser.add_argument("--as-of", type=iso_date, default=None)
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--no-publish", action="store_true")
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--request-delay", type=float, default=0.1)
        parser.add_argument("--max-attempts", type=int, default=3)
        parser.add_argument("--offline-responses", metavar="JSON_FILE")
        parser.add_argument("--fail-fast", action="store_true")

    def handle(self, *args, **options):
        if options["request_delay"] < 0:
            raise CommandError("--request-delay cannot be negative")
        if options["max_attempts"] < 1:
            raise CommandError("--max-attempts must be at least 1")

        as_of = options["as_of"] or (timezone.now().date() - timedelta(days=2))
        systems = (
            RPGSystem.objects.select_related("parent")
            .prefetch_related(
                Prefetch(
                    "wikipedia_mappings",
                    queryset=WikipediaArticleMapping.objects.filter(is_approved=True),
                    to_attr="approved_wikipedia_mappings",
                )
            )
            .order_by(
                Case(
                    When(kind=RPGSystem.Kind.FAMILY, then=Value(0)),
                    default=Value(1),
                    output_field=IntegerField(),
                ),
                "slug",
            )
        )
        if options["systems"]:
            requested = set(options["systems"])
            systems = systems.filter(slug__in=requested)
            found = set(systems.values_list("slug", flat=True))
            missing = requested - found
            if missing:
                raise CommandError(f"Unknown RPG system slug(s): {', '.join(sorted(missing))}")
        else:
            systems = systems.filter(is_active=True)

        try:
            client = (
                OfflineWikimediaClient(options["offline_responses"])
                if options["offline_responses"]
                else WikimediaClient(
                    request_delay=options["request_delay"],
                    max_attempts=options["max_attempts"],
                )
            )
        except (ProviderError, ValueError) as exc:
            raise CommandError(str(exc)) from exc

        processed = skipped = failures = 0
        for system in systems.iterator(chunk_size=100):
            if not options["force"] and PopularitySnapshot.objects.filter(system=system, as_of=as_of).exists():
                skipped += 1
                self.stdout.write(f"skip {system.slug}: snapshot already exists")
                continue

            result = collect_popularity(system, client, as_of)
            self.stdout.write(
                f"{system.slug}: score={result.score} evidence={result.evidence_status}"
                + (" (dry run)" if options["dry_run"] else "")
            )
            processed += 1
            failures += int(result.failed)

            if not options["dry_run"]:
                with transaction.atomic():
                    PopularitySnapshot.objects.update_or_create(
                        system=system,
                        as_of=as_of,
                        defaults={
                            "pageviews_365d": result.pageviews,
                            "wikipedia_language_count": result.language_count,
                            "score": result.score,
                            "evidence_status": result.evidence_status,
                            "provider_complete": result.provider_complete,
                            "details": result.details,
                        },
                    )
                    if not options["no_publish"]:
                        update_fields = ["evidence_status", "popularity_updated_at", "updated_at"]
                        system.evidence_status = result.evidence_status
                        system.popularity_updated_at = timezone.now()
                        if not result.failed:
                            system.popularity_index = result.score
                            update_fields.append("popularity_index")
                        system.save(update_fields=update_fields)

            if result.failed and options["fail_fast"]:
                raise CommandError(f"Provider data incomplete for {system.slug}")

        self.stdout.write(
            self.style.SUCCESS(f"Processed {processed}; skipped {skipped}; provider failures {failures}.")
        )
        if failures:
            raise CommandError(f"Popularity refresh completed with {failures} provider failure(s)")

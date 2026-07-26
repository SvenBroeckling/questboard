import json
import tempfile
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from importlib import import_module
from io import StringIO
from unittest.mock import Mock, patch

import requests
from django.apps import apps
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.core.management import get_commands, load_command_class
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings

from .models import CatalogLanguage, Genre, PopularitySnapshot, RPGSystem, WikipediaArticleMapping
from .popularity import (
    MAX_RETRY_DELAY_SECONDS,
    ProviderError,
    WikimediaClient,
    calculate_attention_index,
    collect_popularity,
)


def complete_pageview_items(as_of, views=1):
    start = as_of - timedelta(days=364)
    return [
        {"timestamp": f"{start + timedelta(days=offset):%Y%m%d}00", "views": views}
        for offset in range(365)
    ]


class RPGSystemModelTests(TestCase):
    def test_slug_is_immutable(self):
        system = RPGSystem.objects.create(slug="immutable-system", name="Immutable System")
        system.slug = "changed-system"
        with self.assertRaises(ValidationError):
            system.save()

    def test_family_and_edition_parent_shape_is_constrained(self):
        family = RPGSystem.objects.create(slug="constraint-family", name="Family")
        edition = RPGSystem(
            slug="constraint-edition",
            name="Edition",
            kind=RPGSystem.Kind.EDITION,
            parent=family,
        )
        edition.full_clean()
        edition.save()

        with self.assertRaises(ValidationError):
            RPGSystem(slug="orphan-edition", name="Orphan", kind=RPGSystem.Kind.EDITION).full_clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            RPGSystem.objects.create(slug="db-orphan", name="DB orphan", kind=RPGSystem.Kind.EDITION)

    def test_edition_parent_must_be_a_family(self):
        family = RPGSystem.objects.create(slug="parent-family", name="Parent")
        edition = RPGSystem.objects.create(
            slug="parent-edition", name="Edition", kind=RPGSystem.Kind.EDITION, parent=family
        )
        invalid = RPGSystem(
            slug="nested-edition", name="Nested", kind=RPGSystem.Kind.EDITION, parent=edition
        )
        with self.assertRaises(ValidationError):
            invalid.full_clean()

    def test_default_ordering_uses_popularity_then_curated_rank_then_name(self):
        popular = RPGSystem.objects.create(
            slug="order-popular", name="Zulu", popularity_index=10, curated_rank=999
        )
        rank_two = RPGSystem.objects.create(slug="order-rank-two", name="Zulu", curated_rank=2)
        rank_ten = RPGSystem.objects.create(slug="order-rank-ten", name="Beta", curated_rank=10)
        unranked = RPGSystem.objects.create(slug="order-unranked", name="Alpha")
        ids = list(
            RPGSystem.objects.filter(pk__in=[popular.pk, rank_two.pk, rank_ten.pk, unranked.pk])
            .values_list("pk", flat=True)
        )
        self.assertEqual(ids, [popular.pk, rank_two.pk, rank_ten.pk, unranked.pk])

    def test_popularity_range_is_database_constrained(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            RPGSystem.objects.create(slug="invalid-score", name="Invalid score", popularity_index=1001)

    def test_curated_rank_is_positive_when_present(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            RPGSystem.objects.create(slug="invalid-rank", name="Invalid rank", curated_rank=0)

    def test_wikipedia_mapping_is_unique_per_system_language_and_title(self):
        system = RPGSystem.objects.create(slug="mapping-system", name="Mapping System")
        values = {"system": system, "language_code": "en", "title": "Mapping System"}
        WikipediaArticleMapping.objects.create(**values)
        with self.assertRaises(IntegrityError), transaction.atomic():
            WikipediaArticleMapping.objects.create(**values)


class SeedCatalogTests(TestCase):
    def test_seed_has_required_scale_and_family_edition_coverage(self):
        self.assertGreaterEqual(RPGSystem.objects.filter(kind=RPGSystem.Kind.FAMILY).count(), 200)
        self.assertGreaterEqual(RPGSystem.objects.filter(kind=RPGSystem.Kind.EDITION).count(), 10)

    def test_seed_spans_catalog_categories(self):
        representatives = {
            "dungeons-and-dragons",  # mainstream
            "blades-in-the-dark",  # indie/story
            "old-school-essentials",  # OSR
            "ryuutama",  # Japanese origin
            "the-dark-eye",  # German origin
            "tormenta20",  # Brazilian origin
            "empire-of-the-petal-throne",  # legacy
            "mechanical-dream",  # uncommon
        }
        self.assertEqual(
            set(RPGSystem.objects.filter(slug__in=representatives).values_list("slug", flat=True)),
            representatives,
        )
        language_codes = set(
            RPGSystem.objects.filter(slug__in=representatives)
            .values_list("language_availability__language__code", flat=True)
        )
        self.assertTrue({"de", "ja", "pt"}.issubset(language_codes))

    def test_verified_major_records_have_mappings_and_links(self):
        dnd = RPGSystem.objects.get(slug="dungeons-and-dragons")
        self.assertTrue(dnd.summary)
        self.assertTrue(dnd.links.filter(kind="official").exists())
        self.assertTrue(dnd.wikipedia_mappings.filter(is_approved=True).exists())

    def test_localized_names_and_compatible_releases_are_not_duplicate_families(self):
        dark_eye = RPGSystem.objects.get(slug="the-dark-eye")
        self.assertEqual(dark_eye.original_name, "Das Schwarze Auge")
        self.assertTrue(dark_eye.aliases.filter(name="L'Œil noir", language_code="fr").exists())
        self.assertFalse(RPGSystem.objects.filter(slug="l-oeil-noir").exists())

        kult = RPGSystem.objects.get(slug="kult")
        self.assertEqual(RPGSystem.objects.get(slug="kult-divinity-lost").parent, kult)
        drakar = RPGSystem.objects.get(slug="drakar-och-demoner")
        self.assertEqual(RPGSystem.objects.get(slug="dragonbane").parent, drakar)

    def test_current_prominent_systems_are_seeded(self):
        slugs = {
            "daggerheart",
            "draw-steel",
            "coyote-and-crow",
            "wanderhome",
            "thousand-year-old-vampire",
        }
        self.assertEqual(
            set(RPGSystem.objects.filter(slug__in=slugs).values_list("slug", flat=True)),
            slugs,
        )

    def test_seed_curated_ranks_follow_family_order_and_place_editions_after_parent(self):
        dnd = RPGSystem.objects.get(slug="dungeons-and-dragons")
        dnd_5e = RPGSystem.objects.get(slug="dnd-5e")
        pathfinder = RPGSystem.objects.get(slug="pathfinder")
        self.assertLess(dnd.curated_rank, dnd_5e.curated_rank)
        self.assertLess(dnd_5e.curated_rank, pathfinder.curated_rank)
        self.assertFalse(RPGSystem.objects.filter(curated_rank__isnull=True).exists())

    def test_corrected_pre_release_slugs_are_seeded(self):
        self.assertTrue(RPGSystem.objects.filter(slug="wushu", name="Wushu").exists())
        self.assertTrue(
            RPGSystem.objects.filter(slug="the-23rd-letter", name="The 23rd Letter").exists()
        )
        self.assertFalse(RPGSystem.objects.filter(slug__in={"waushu", "twenty-four-rpg"}).exists())

    def test_seed_forward_and_reverse_policy_are_reapplication_safe(self):
        references = import_module("rpgs.migrations.0002_seed_reference_data")
        catalog = import_module("rpgs.migrations.0003_seed_initial_catalog")
        before = (RPGSystem.objects.count(), Genre.objects.count(), CatalogLanguage.objects.count())

        catalog.preserve_catalog_on_reverse(apps, None)
        references.preserve_reference_data_on_reverse(apps, None)
        self.assertEqual(
            (RPGSystem.objects.count(), Genre.objects.count(), CatalogLanguage.objects.count()),
            before,
        )

        references.seed_reference_data(apps, None)
        catalog.seed_catalog(apps, None)
        self.assertEqual(
            (RPGSystem.objects.count(), Genre.objects.count(), CatalogLanguage.objects.count()),
            before,
        )


class AttentionIndexTests(TestCase):
    def test_formula_boundaries_and_caps(self):
        self.assertEqual(calculate_attention_index(0, 0), 0)
        self.assertEqual(calculate_attention_index(10_000_000, 100), 1000)
        self.assertEqual(calculate_attention_index(100_000_000, 1000), 1000)
        with self.assertRaises(ValueError):
            calculate_attention_index(-1, 0)

    def test_formula_uses_half_up_integer_result(self):
        self.assertEqual(calculate_attention_index(1_000, 10), 442)

    def test_edition_without_evidence_inherits_parent_score(self):
        parent = RPGSystem.objects.create(slug="inherit-parent", name="Parent", popularity_index=612)
        edition = RPGSystem.objects.create(
            slug="inherit-edition",
            name="Edition",
            kind=RPGSystem.Kind.EDITION,
            parent=parent,
        )
        result = collect_popularity(edition, Mock(), date(2026, 7, 25))
        self.assertEqual(result.score, 612)
        self.assertEqual(result.evidence_status, RPGSystem.EvidenceStatus.INHERITED)

    def test_configured_evidence_reports_complete_and_unconfigured_family_reports_none(self):
        complete = RPGSystem.objects.create(
            slug="complete-evidence", name="Complete Evidence", wikidata_id="Q987654321"
        )
        WikipediaArticleMapping.objects.create(
            system=complete,
            language_code="en",
            title="Complete Evidence",
            is_approved=True,
        )
        client = Mock()
        client.pageviews.return_value = 12_345
        client.sitelinks.return_value = 17

        result = collect_popularity(complete, client, date(2026, 7, 25))
        none_result = collect_popularity(
            RPGSystem.objects.create(slug="no-evidence", name="No Evidence"),
            client,
            date(2026, 7, 25),
        )

        self.assertEqual(result.evidence_status, RPGSystem.EvidenceStatus.COMPLETE)
        self.assertTrue(result.provider_complete)
        self.assertEqual(none_result.score, 0)
        self.assertEqual(none_result.evidence_status, RPGSystem.EvidenceStatus.NONE)

    def test_wikimedia_client_retries_transient_response(self):
        transient = Mock(status_code=429, headers={"Retry-After": "0"})
        success = Mock(status_code=200, headers={})
        success.raise_for_status.return_value = None
        as_of = date(2026, 7, 25)
        success.json.return_value = {"items": complete_pageview_items(as_of, views=2)}
        get = Mock(side_effect=[transient, success])
        client = WikimediaClient(max_attempts=2, request_delay=0, http_get=get, sleep=Mock())
        self.assertEqual(client.pageviews("en", "Example", as_of), 730)
        self.assertEqual(get.call_count, 2)

    def test_wikimedia_client_retries_transient_5xx(self):
        as_of = date(2026, 7, 25)
        transient = Mock(status_code=503, headers={})
        success = Mock(status_code=200, headers={})
        success.raise_for_status.return_value = None
        success.json.return_value = {"items": complete_pageview_items(as_of)}
        get = Mock(side_effect=[transient, success])
        client = WikimediaClient(max_attempts=2, request_delay=0, http_get=get, sleep=Mock())
        self.assertEqual(client.pageviews("en", "Example", as_of), 365)
        self.assertEqual(get.call_count, 2)

    def test_wikimedia_client_retries_network_failure(self):
        as_of = date(2026, 7, 25)
        success = Mock(status_code=200, headers={})
        success.raise_for_status.return_value = None
        success.json.return_value = {"items": complete_pageview_items(as_of)}
        get = Mock(side_effect=[requests.ConnectionError("offline"), success])
        client = WikimediaClient(max_attempts=2, request_delay=0, http_get=get, sleep=Mock())
        self.assertEqual(client.pageviews("en", "Example", as_of), 365)
        self.assertEqual(get.call_count, 2)

    def test_wikimedia_client_does_not_retry_permanent_4xx(self):
        response = Mock(status_code=404, headers={})
        get = Mock(return_value=response)
        sleep = Mock()
        client = WikimediaClient(max_attempts=3, request_delay=0, http_get=get, sleep=sleep)
        with self.assertRaisesRegex(ProviderError, "HTTP 404"):
            client.pageviews("en", "Missing", date(2026, 7, 25))
        get.assert_called_once()
        sleep.assert_not_called()

    def test_pageviews_accepts_exact_complete_365_day_window(self):
        as_of = date(2026, 7, 25)
        response = Mock(status_code=200, headers={})
        response.raise_for_status.return_value = None
        response.json.return_value = {"items": complete_pageview_items(as_of, views=3)}
        client = WikimediaClient(request_delay=0, http_get=Mock(return_value=response))
        self.assertEqual(client.pageviews("en", "Example", as_of), 1095)

    def test_pageviews_rejects_truncated_final_day(self):
        as_of = date(2026, 7, 25)
        items = complete_pageview_items(as_of)[:-1]
        response = Mock(status_code=200, headers={})
        response.raise_for_status.return_value = None
        response.json.return_value = {"items": items}
        with self.assertRaises(ProviderError):
            WikimediaClient(request_delay=0, http_get=Mock(return_value=response)).pageviews(
                "en", "Example", as_of
            )

    def test_pageviews_rejects_duplicate_day(self):
        as_of = date(2026, 7, 25)
        items = complete_pageview_items(as_of)
        items[-1] = items[0].copy()
        response = Mock(status_code=200, headers={})
        response.raise_for_status.return_value = None
        response.json.return_value = {"items": items}
        with self.assertRaises(ProviderError):
            WikimediaClient(request_delay=0, http_get=Mock(return_value=response)).pageviews(
                "en", "Example", as_of
            )

    def test_pageviews_rejects_out_of_window_day(self):
        as_of = date(2026, 7, 25)
        items = complete_pageview_items(as_of)
        items[0] = {"timestamp": f"{as_of - timedelta(days=365):%Y%m%d}00", "views": 1}
        response = Mock(status_code=200, headers={})
        response.raise_for_status.return_value = None
        response.json.return_value = {"items": items}
        with self.assertRaises(ProviderError):
            WikimediaClient(request_delay=0, http_get=Mock(return_value=response)).pageviews(
                "en", "Example", as_of
            )

    def test_retry_after_http_date_is_supported_and_capped(self):
        now = datetime(2026, 7, 26, 12, 0, tzinfo=UTC)
        client = WikimediaClient(now=lambda: now)
        self.assertEqual(
            client._retry_delay(format_datetime(now + timedelta(seconds=17)), 1),
            17,
        )
        self.assertEqual(
            client._retry_delay(format_datetime(now + timedelta(hours=1)), 1),
            MAX_RETRY_DELAY_SECONDS,
        )
        self.assertEqual(client._retry_delay("999", 1), MAX_RETRY_DELAY_SECONDS)

    @override_settings(RPG_CATALOG_WIKIMEDIA_USER_AGENT="QuestBoard catalog test/1.0 (admin@example.test)")
    def test_configured_user_agent_is_sent(self):
        as_of = date(2026, 7, 25)
        response = Mock(status_code=200, headers={})
        response.raise_for_status.return_value = None
        response.json.return_value = {"items": complete_pageview_items(as_of)}
        get = Mock(return_value=response)
        WikimediaClient(request_delay=0, http_get=get).pageviews("en", "Example", as_of)
        self.assertEqual(
            get.call_args.kwargs["headers"]["User-Agent"],
            "QuestBoard catalog test/1.0 (admin@example.test)",
        )

    def test_wikimedia_client_wraps_network_failure(self):
        client = WikimediaClient(
            max_attempts=1,
            request_delay=0,
            http_get=Mock(side_effect=requests.ConnectionError("offline")),
        )
        with self.assertRaisesRegex(RuntimeError, "Wikimedia request failed"):
            client.pageviews("en", "Example", date(2026, 7, 25))


class RefreshPopularityCommandTests(TestCase):
    as_of = "2026-07-25"

    def setUp(self):
        self.system = RPGSystem.objects.create(slug="command-system", name="Command System")
        WikipediaArticleMapping.objects.create(
            system=self.system,
            language_code="en",
            title="Command System",
            is_approved=True,
        )

    def offline_file(self, payload):
        file = tempfile.NamedTemporaryFile(mode="w", suffix=".json", encoding="utf-8", delete=False)
        json.dump(payload, file)
        file.close()
        self.addCleanup(lambda: __import__("os").unlink(file.name))
        return file.name

    def test_all_documented_options_parse(self):
        app_name = get_commands()["refresh_rpg_popularity"]
        command = load_command_class(app_name, "refresh_rpg_popularity")
        options = command.create_parser("manage.py", "refresh_rpg_popularity").parse_args(
            [
                "--system", self.system.slug,
                "--system", "another-system",
                "--as-of", self.as_of,
                "--dry-run",
                "--no-publish",
                "--force",
                "--request-delay", "0",
                "--max-attempts", "1",
                "--offline-responses", "responses.json",
                "--fail-fast",
            ]
        )

        self.assertEqual(options.systems, [self.system.slug, "another-system"])
        self.assertEqual(options.as_of, date(2026, 7, 25))
        self.assertTrue(options.dry_run)
        self.assertTrue(options.no_publish)
        self.assertTrue(options.force)
        self.assertEqual(options.request_delay, 0)
        self.assertEqual(options.max_attempts, 1)
        self.assertEqual(options.offline_responses, "responses.json")
        self.assertTrue(options.fail_fast)

    @patch("rpgs.management.commands.refresh_rpg_popularity.timezone.now")
    def test_default_as_of_is_two_utc_days_before_execution(self, now):
        now.return_value = datetime(2026, 7, 26, 23, 30, tzinfo=UTC)
        system = RPGSystem.objects.create(slug="default-date-system", name="Default Date System")
        fixture = self.offline_file({})
        call_command(
            "refresh_rpg_popularity",
            system=[system.slug],
            offline_responses=fixture,
        )
        self.assertTrue(
            PopularitySnapshot.objects.filter(system=system, as_of=date(2026, 7, 24)).exists()
        )

    def test_dry_run_reads_offline_data_without_writes(self):
        fixture = self.offline_file({"pageviews": {"en|Command System": 10_000}, "sitelinks": {}})
        output = StringIO()
        call_command(
            "refresh_rpg_popularity",
            system=[self.system.slug],
            as_of=self.as_of,
            dry_run=True,
            offline_responses=fixture,
            stdout=output,
        )
        self.assertIn("dry run", output.getvalue())
        self.assertFalse(PopularitySnapshot.objects.filter(system=self.system).exists())
        self.system.refresh_from_db()
        self.assertEqual(self.system.popularity_index, 0)

    def test_offline_refresh_and_repeat_are_idempotent(self):
        fixture = self.offline_file({"pageviews": {"en|Command System": 50_000}, "sitelinks": {}})
        options = {
            "system": [self.system.slug],
            "as_of": self.as_of,
            "offline_responses": fixture,
        }
        call_command("refresh_rpg_popularity", **options)
        snapshot = PopularitySnapshot.objects.get(system=self.system)
        self.assertEqual(snapshot.pageviews_365d, 50_000)
        self.assertEqual(snapshot.evidence_status, RPGSystem.EvidenceStatus.PARTIAL)
        call_command("refresh_rpg_popularity", **options)
        self.assertEqual(PopularitySnapshot.objects.filter(system=self.system).count(), 1)

    def test_force_replaces_same_day_snapshot_and_publishes_new_score(self):
        first_fixture = self.offline_file(
            {"pageviews": {"en|Command System": 1_000}, "sitelinks": {}}
        )
        second_fixture = self.offline_file(
            {"pageviews": {"en|Command System": 1_000_000}, "sitelinks": {}}
        )
        options = {"system": [self.system.slug], "as_of": self.as_of}
        call_command("refresh_rpg_popularity", offline_responses=first_fixture, **options)
        old_score = PopularitySnapshot.objects.get(system=self.system).score

        call_command(
            "refresh_rpg_popularity", offline_responses=second_fixture, force=True, **options
        )

        snapshot = PopularitySnapshot.objects.get(system=self.system)
        self.system.refresh_from_db()
        self.assertGreater(snapshot.score, old_score)
        self.assertEqual(self.system.popularity_index, snapshot.score)
        self.assertEqual(PopularitySnapshot.objects.filter(system=self.system).count(), 1)

    def test_invalid_retry_and_delay_options_are_rejected(self):
        with self.assertRaisesRegex(CommandError, "request-delay cannot be negative"):
            call_command("refresh_rpg_popularity", request_delay=-0.1, dry_run=True)
        with self.assertRaisesRegex(CommandError, "max-attempts must be at least 1"):
            call_command("refresh_rpg_popularity", max_attempts=0, dry_run=True)

    def test_no_publish_records_snapshot_only(self):
        fixture = self.offline_file({"pageviews": {"en|Command System": 100_000}, "sitelinks": {}})
        call_command(
            "refresh_rpg_popularity",
            system=[self.system.slug],
            as_of=self.as_of,
            offline_responses=fixture,
            no_publish=True,
        )
        self.assertTrue(PopularitySnapshot.objects.filter(system=self.system).exists())
        self.system.refresh_from_db()
        self.assertEqual(self.system.popularity_index, 0)
        self.assertEqual(self.system.evidence_status, RPGSystem.EvidenceStatus.NONE)

    def test_provider_failure_preserves_previous_score_and_returns_failure(self):
        self.system.popularity_index = 733
        self.system.evidence_status = RPGSystem.EvidenceStatus.COMPLETE
        self.system.save(update_fields=["popularity_index", "evidence_status", "updated_at"])
        fixture = self.offline_file(
            {
                "pageviews": {},
                "sitelinks": {},
                "failures": {"pageviews": {"en|Command System": "provider unavailable"}},
            }
        )
        with self.assertRaises(CommandError):
            call_command(
                "refresh_rpg_popularity",
                system=[self.system.slug],
                as_of=self.as_of,
                offline_responses=fixture,
            )
        self.system.refresh_from_db()
        self.assertEqual(self.system.popularity_index, 733)
        self.assertEqual(self.system.evidence_status, RPGSystem.EvidenceStatus.STALE)
        snapshot = PopularitySnapshot.objects.get(system=self.system)
        self.assertEqual(snapshot.score, 733)
        self.assertFalse(snapshot.provider_complete)

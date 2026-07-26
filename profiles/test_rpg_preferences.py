from importlib import import_module
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.mail import BadHeaderError
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.db.models.query import QuerySet
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from rpgs.models import RPGAlias, RPGLink, RPGSystem

from .models import RPGSystemSuggestion, User, UserRPGPreference
from .services import create_private_rpg_suggestion
from .views import build_rpg_preference_groups


class RPGPreferenceTestMixin:
    def create_system(self, name, popularity=0, **kwargs):
        return RPGSystem.objects.create(
            slug=kwargs.pop("slug", "test-" + name.lower().replace(" ", "-")),
            name=name,
            popularity_index=popularity,
            **kwargs,
        )


class RPGPreferenceModelTests(RPGPreferenceTestMixin, TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="mira", email="mira@example.com")
        self.system = self.create_system("Test Dragonbane", popularity=80)

    def test_preference_categories_and_uniqueness(self):
        self.assertEqual(
            set(UserRPGPreference.Category.values),
            {"player_seeking_group", "group_seeking_gm", "gm_available"},
        )
        UserRPGPreference.objects.create(
            user=self.user,
            rpg_system=self.system,
            category=UserRPGPreference.Category.GM_AVAILABLE,
        )

        with self.assertRaises(IntegrityError), transaction.atomic():
            UserRPGPreference.objects.create(
                user=self.user,
                rpg_system=self.system,
                category=UserRPGPreference.Category.GM_AVAILABLE,
            )

    def test_profile_migration_depends_on_catalog_schema_not_seed_state(self):
        migration = import_module("profiles.migrations.0008_rpg_preferences").Migration

        self.assertIn(("rpgs", "0001_initial"), migration.dependencies)
        self.assertFalse(any(app == "rpgs" and name.startswith("0003_") for app, name in migration.dependencies))

    def test_same_system_can_be_selected_in_all_three_overlapping_categories(self):
        for category in UserRPGPreference.Category.values:
            UserRPGPreference.objects.create(
                user=self.user,
                rpg_system=self.system,
                category=category,
            )

        self.assertEqual(
            set(self.user.rpg_preferences.values_list("category", flat=True)),
            set(UserRPGPreference.Category.values),
        )

    def test_user_deletion_cascades_and_system_deletion_is_protected(self):
        preference = UserRPGPreference.objects.create(
            user=self.user,
            rpg_system=self.system,
            category=UserRPGPreference.Category.PLAYER_SEEKING_GROUP,
        )

        with self.assertRaises(ProtectedError):
            self.system.delete()
        self.user.delete()
        self.assertFalse(UserRPGPreference.objects.filter(pk=preference.pk).exists())

    def test_suggestion_rejects_blank_name_and_incomplete_approval(self):
        with self.assertRaises(ValidationError):
            RPGSystemSuggestion(submitted_by=self.user, suggested_name="   ").full_clean()

        suggestion = RPGSystemSuggestion(
            submitted_by=self.user,
            suggested_name="A good system",
            status=RPGSystemSuggestion.Status.APPROVED,
        )
        with self.assertRaises(ValidationError) as error:
            suggestion.full_clean()
        self.assertIn("approved_system", error.exception.message_dict)
        self.assertIn("reviewed_by", error.exception.message_dict)
        self.assertIn("reviewed_at", error.exception.message_dict)

        suggestion.approved_system = self.system
        suggestion.reviewed_by = self.user
        suggestion.reviewed_at = timezone.now()
        suggestion.full_clean()

    def test_suggestion_rejects_line_breaks_and_pending_draft_names_are_unique_per_category(self):
        with self.assertRaises(ValidationError):
            RPGSystemSuggestion(submitted_by=self.user, suggested_name="Bad\nName").full_clean()

        first = RPGSystemSuggestion.objects.create(
            submitted_by=self.user,
            suggested_name="Case Folded",
            category=UserRPGPreference.Category.GM_AVAILABLE,
            suggested_system=self.system,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            RPGSystemSuggestion.objects.create(
                submitted_by=self.user,
                suggested_name="case folded",
                category=UserRPGPreference.Category.GM_AVAILABLE,
                suggested_system=self.system,
            )
        self.assertTrue(RPGSystemSuggestion.objects.filter(pk=first.pk).exists())

    def test_duplicate_constraint_integrity_error_rolls_back_draft_creation(self):
        with patch("profiles.services.RPGSystemSuggestion.save", side_effect=IntegrityError):
            with self.assertRaises(ValidationError):
                create_private_rpg_suggestion(
                    user=self.user,
                    name="Rollback Draft",
                    category=UserRPGPreference.Category.GM_AVAILABLE,
                )

        self.assertFalse(RPGSystem.objects.filter(name="Rollback Draft").exists())

    def test_approved_suggestion_survives_reviewer_deletion_and_remains_valid(self):
        reviewer = User.objects.create_user(username="reviewer", email="reviewer@example.com")
        suggestion = RPGSystemSuggestion.objects.create(
            submitted_by=self.user,
            suggested_name="Auditable system",
            status=RPGSystemSuggestion.Status.APPROVED,
            approved_system=self.system,
            reviewed_by=reviewer,
            reviewed_at=timezone.now(),
        )

        reviewer.delete()
        suggestion.refresh_from_db()

        self.assertIsNone(suggestion.reviewed_by)
        self.assertIsNotNone(suggestion.reviewed_at)
        suggestion.full_clean()

    def test_approved_system_is_protected_and_submitter_deletion_still_cascades(self):
        reviewer = User.objects.create_user(username="reviewer", email="reviewer@example.com")
        suggestion = RPGSystemSuggestion.objects.create(
            submitted_by=self.user,
            suggested_name="Durable catalog reference",
            status=RPGSystemSuggestion.Status.APPROVED,
            approved_system=self.system,
            reviewed_by=reviewer,
            reviewed_at=timezone.now(),
        )

        with self.assertRaises(ProtectedError):
            self.system.delete()

        self.user.delete()
        self.assertFalse(RPGSystemSuggestion.objects.filter(pk=suggestion.pk).exists())
        self.assertTrue(RPGSystem.objects.filter(pk=self.system.pk).exists())

    def test_submitting_user_deletion_cascades_to_suggestions(self):
        suggestion = RPGSystemSuggestion.objects.create(
            submitted_by=self.user,
            suggested_name="A suggested system",
        )

        self.user.delete()

        self.assertFalse(RPGSystemSuggestion.objects.filter(pk=suggestion.pk).exists())

    def test_admin_approval_records_system_reviewer_and_review_time(self):
        self.user.is_staff = True
        self.user.is_superuser = True
        self.user.save(update_fields=["is_staff", "is_superuser"])
        suggestion = RPGSystemSuggestion.objects.create(
            submitted_by=self.user,
            suggested_name="A moderated system",
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("admin:profiles_rpgsystemsuggestion_change", args=[suggestion.pk]),
            {
                "submitted_by": self.user.pk,
                "suggested_name": suggestion.suggested_name,
                "reference_url": "",
                "notes": "",
                "status": RPGSystemSuggestion.Status.APPROVED,
                "approved_system": self.system.pk,
                "expected_status": RPGSystemSuggestion.Status.PENDING,
                "_save": "Save",
            },
        )

        self.assertEqual(response.status_code, 302)
        suggestion.refresh_from_db()
        self.assertEqual(suggestion.status, RPGSystemSuggestion.Status.APPROVED)
        self.assertEqual(suggestion.approved_system, self.system)
        self.assertEqual(suggestion.reviewed_by, self.user)
        self.assertIsNotNone(suggestion.reviewed_at)

    def test_existing_suggestion_admin_post_locks_the_row_before_processing(self):
        self.user.is_staff = True
        self.user.is_superuser = True
        self.user.save(update_fields=["is_staff", "is_superuser"])
        suggestion = RPGSystemSuggestion.objects.create(
            submitted_by=self.user,
            suggested_name="Lock before moderation",
        )
        self.client.force_login(self.user)

        with patch.object(
            RPGSystemSuggestion.objects,
            "select_for_update",
            wraps=RPGSystemSuggestion.objects.select_for_update,
        ) as select_for_update:
            response = self.client.post(
                reverse("admin:profiles_rpgsystemsuggestion_change", args=[suggestion.pk]),
                {
                    "submitted_by": self.user.pk,
                    "suggested_name": suggestion.suggested_name,
                    "reference_url": "",
                    "notes": "",
                    "status": RPGSystemSuggestion.Status.APPROVED,
                    "approved_system": self.system.pk,
                    "expected_status": RPGSystemSuggestion.Status.PENDING,
                    "_save": "Save",
                },
            )

        self.assertEqual(response.status_code, 302)
        select_for_update.assert_called_once()

    def test_admin_moderation_transitions_cleanup_and_do_not_restamp_edits(self):
        self.user.is_staff = True
        self.user.is_superuser = True
        self.user.save(update_fields=["is_staff", "is_superuser"])
        suggestion = RPGSystemSuggestion.objects.create(
            submitted_by=self.user,
            suggested_name="Transition system",
        )
        self.client.force_login(self.user)
        url = reverse("admin:profiles_rpgsystemsuggestion_change", args=[suggestion.pk])

        def moderate(status, notes="", approved_system=None):
            response = self.client.post(
                url,
                {
                    "submitted_by": self.user.pk,
                    "suggested_name": suggestion.suggested_name,
                    "reference_url": "",
                    "notes": notes,
                    "status": status,
                    "approved_system": approved_system.pk if approved_system else "",
                    "expected_status": suggestion.status,
                    "_save": "Save",
                },
            )
            self.assertEqual(response.status_code, 302)
            suggestion.refresh_from_db()

        moderate(RPGSystemSuggestion.Status.APPROVED, approved_system=self.system)
        approved_at = suggestion.reviewed_at
        moderate(
            RPGSystemSuggestion.Status.APPROVED,
            notes="Later approved edit",
            approved_system=self.system,
        )
        self.assertEqual(suggestion.reviewed_at, approved_at)

        moderate(
            RPGSystemSuggestion.Status.REJECTED,
            approved_system=self.system,
        )
        rejected_at = suggestion.reviewed_at
        self.assertIsNone(suggestion.approved_system)
        self.assertNotEqual(rejected_at, approved_at)
        moderate(RPGSystemSuggestion.Status.REJECTED, notes="Later rejected edit")
        self.assertEqual(suggestion.reviewed_at, rejected_at)
        self.assertIsNone(suggestion.approved_system)

        moderate(RPGSystemSuggestion.Status.PENDING)
        self.assertIsNone(suggestion.approved_system)
        self.assertIsNone(suggestion.reviewed_by)
        self.assertIsNone(suggestion.reviewed_at)

        moderate(
            RPGSystemSuggestion.Status.REJECTED,
            approved_system=self.system,
        )
        self.assertIsNone(suggestion.approved_system)
        self.assertEqual(suggestion.reviewed_by, self.user)
        self.assertIsNotNone(suggestion.reviewed_at)

        moderate(RPGSystemSuggestion.Status.APPROVED, approved_system=self.system)
        self.assertEqual(suggestion.approved_system, self.system)
        self.assertEqual(suggestion.reviewed_by, self.user)
        self.assertIsNotNone(suggestion.reviewed_at)

        moderate(RPGSystemSuggestion.Status.PENDING)
        self.assertIsNone(suggestion.approved_system)
        self.assertIsNone(suggestion.reviewed_by)
        self.assertIsNone(suggestion.reviewed_at)

    def test_group_helper_orders_popular_systems_and_includes_empty_categories(self):
        less_popular = self.create_system("Ars Magica", popularity=10)
        for system in (less_popular, self.system):
            UserRPGPreference.objects.create(
                user=self.user,
                rpg_system=system,
                category=UserRPGPreference.Category.GM_AVAILABLE,
            )

        with self.assertNumQueries(1):
            groups = build_rpg_preference_groups(self.user)

        self.assertEqual(len(groups), 3)
        self.assertEqual(
            {group["category"]: str(group["label"]) for group in groups},
            {
                "player_seeking_group": "Looking for a group as Player",
                "group_seeking_gm": "Group looking for a GM",
                "gm_available": "Available as GM",
            },
        )
        gm_group = next(group for group in groups if group["category"] == "gm_available")
        self.assertEqual(
            [preference.rpg_system for preference in gm_group["preferences"]],
            [self.system, less_popular],
        )

    def test_preference_ordering_uses_popularity_then_curated_rank_with_null_last(self):
        most_popular = self.create_system(
            "Ordering High Popularity", popularity=90, curated_rank=999
        )
        curated_first = self.create_system(
            "Ordering Curated Z", popularity=50, curated_rank=1
        )
        curated_second = self.create_system(
            "Ordering Curated A", popularity=50, curated_rank=2
        )
        uncurated = self.create_system("Ordering Uncurated", popularity=50)
        expected = [most_popular, curated_first, curated_second, uncurated]
        for system in expected:
            UserRPGPreference.objects.create(
                user=self.user,
                rpg_system=system,
                category=UserRPGPreference.Category.PLAYER_SEEKING_GROUP,
            )

        default_order = [
            preference.rpg_system
            for preference in self.user.rpg_preferences.filter(
                category=UserRPGPreference.Category.PLAYER_SEEKING_GROUP
            )
        ]
        groups = build_rpg_preference_groups(self.user)
        grouped_order = [
            preference.rpg_system
            for preference in next(
                group for group in groups if group["category"] == "player_seeking_group"
            )["preferences"]
        ]

        self.assertEqual(default_order, expected)
        self.assertEqual(grouped_order, expected)


class RPGSystemSuggestionAdminActionTests(RPGPreferenceTestMixin, TestCase):
    action_name = "accept_selected_suggestions"

    def setUp(self):
        self.submitter = User.objects.create_user(username="mira", email="mira@example.com")
        self.reviewer = User.objects.create_superuser(
            username="reviewer", email="reviewer@example.com", password="secret-pass"
        )
        self.client.force_login(self.reviewer)
        self.url = reverse("admin:profiles_rpgsystemsuggestion_changelist")

    def suggestion(self, name, **kwargs):
        return RPGSystemSuggestion.objects.create(
            submitted_by=self.submitter, suggested_name=name, **kwargs
        )

    def accept(self, *suggestions):
        return self.client.post(
            self.url,
            {"action": self.action_name, "_selected_action": [item.pk for item in suggestions]},
            follow=True,
        )

    def test_action_approves_selected_suggestions_and_creates_reference_links(self):
        first = self.suggestion("  Starfall  ", reference_url="https://example.com/starfall")
        second = self.suggestion("Moonfall")
        response = self.accept(first, second)

        self.assertEqual(response.status_code, 200)
        first.refresh_from_db()
        second.refresh_from_db()
        for suggestion in (first, second):
            self.assertEqual(suggestion.status, suggestion.Status.APPROVED)
            self.assertEqual(suggestion.reviewed_by, self.reviewer)
            self.assertIsNotNone(suggestion.reviewed_at)
            self.assertEqual(suggestion.approved_system.kind, RPGSystem.Kind.FAMILY)
            self.assertTrue(suggestion.approved_system.is_active)
            self.assertEqual(suggestion.approved_system.lifecycle_status, RPGSystem.LifecycleStatus.UNKNOWN)
        self.assertEqual(first.suggested_name, "Starfall")
        link = RPGLink.objects.get(system=first.approved_system)
        self.assertEqual(link.kind, RPGLink.Kind.REFERENCE)
        self.assertEqual(link.url, first.reference_url)
        self.assertEqual(first.approved_system.official_url, "")

    def test_merge_does_not_restore_a_removed_draft_preference(self):
        active = self.create_system("Existing Private Draft", slug="existing-private-draft")
        draft = self.create_system("Private Draft", slug="private-draft", is_active=False)
        suggestion = RPGSystemSuggestion.objects.create(
            submitted_by=self.submitter,
            suggested_name="Existing Private Draft",
            category=UserRPGPreference.Category.GM_AVAILABLE,
            suggested_system=draft,
        )
        # The owner opted out after submitting, before moderation.
        self.accept(suggestion)

        suggestion.refresh_from_db()
        self.assertEqual(suggestion.approved_system, active)
        self.assertFalse(
            UserRPGPreference.objects.filter(
                user=self.submitter, rpg_system=active, category=suggestion.category
            ).exists()
        )

    def test_action_clears_admin_select_related_before_locking_suggestions(self):
        suggestion = self.suggestion("Lock only suggestions")
        original_select_for_update = QuerySet.select_for_update
        locking_calls = []

        def select_for_update(queryset, *args, **kwargs):
            if queryset.model is RPGSystemSuggestion:
                locking_calls.append((queryset.query.select_related, kwargs))
            return original_select_for_update(queryset, *args, **kwargs)

        with patch.object(QuerySet, "select_for_update", autospec=True, side_effect=select_for_update):
            response = self.accept(suggestion)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(locking_calls, [(False, {"of": ("self",)})])

    def test_duplicate_names_reuse_one_existing_system_and_link_idempotently(self):
        existing = self.create_system("Existing Game", slug="existing-game")
        first = self.suggestion("existing game", reference_url="https://example.com/reference")
        second = self.suggestion("Existing Game", reference_url="https://example.com/reference")
        self.accept(first, second)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.approved_system, existing)
        self.assertEqual(second.approved_system, existing)
        self.assertEqual(RPGLink.objects.filter(system=existing).count(), 1)

    def test_original_name_and_alias_matches_reuse_existing_systems(self):
        original_name_system = self.create_system(
            "Localized Game", slug="localized-game", original_name="Original Game"
        )
        alias_system = self.create_system("Alias Game", slug="alias-game")
        RPGAlias.objects.create(system=alias_system, name="Old Alias")
        original_name_suggestion = self.suggestion("original game")
        alias_suggestion = self.suggestion("old alias")

        self.accept(original_name_suggestion, alias_suggestion)

        original_name_suggestion.refresh_from_db()
        alias_suggestion.refresh_from_db()
        self.assertEqual(original_name_suggestion.approved_system, original_name_system)
        self.assertEqual(alias_suggestion.approved_system, alias_system)

    def test_ambiguous_catalog_match_rolls_back_the_entire_selected_batch(self):
        first = self.suggestion("Will Roll Back")
        ambiguous = self.suggestion("Shared Name")
        self.create_system("First Match", slug="first-match", original_name="Shared Name")
        second_match = self.create_system("Second Match", slug="second-match")
        RPGAlias.objects.create(system=second_match, name="Shared Name")

        response = self.accept(first, ambiguous)

        first.refresh_from_db()
        ambiguous.refresh_from_db()
        self.assertEqual(first.status, first.Status.PENDING)
        self.assertEqual(ambiguous.status, ambiguous.Status.PENDING)
        self.assertFalse(RPGSystem.objects.filter(name="Will Roll Back").exists())
        self.assertContains(response, "Could not accept selected suggestions")

    def test_slug_collisions_are_suffixed_and_non_latin_names_fall_back(self):
        self.create_system("Existing Slug", slug="slug-collision")
        self.create_system("Existing Fallback", slug="rpg-system")
        collision = self.suggestion("Slug Collision!")
        non_latin = self.suggestion("你好")
        self.accept(collision, non_latin)
        collision.refresh_from_db()
        non_latin.refresh_from_db()
        self.assertEqual(collision.approved_system.slug, "slug-collision-2")
        self.assertEqual(non_latin.approved_system.slug, "rpg-system-2")

    def test_already_moderated_suggestions_are_skipped_and_reported(self):
        pending = self.suggestion("Pending Game")
        approved_system = self.create_system("Approved Game")
        approved = self.suggestion(
            "Already Approved", status=RPGSystemSuggestion.Status.APPROVED,
            approved_system=approved_system, reviewed_by=self.reviewer, reviewed_at=timezone.now(),
        )
        rejected = self.suggestion(
            "Already Rejected", status=RPGSystemSuggestion.Status.REJECTED,
            reviewed_by=self.reviewer, reviewed_at=timezone.now(),
        )
        response = self.accept(pending, approved, rejected)
        approved.refresh_from_db()
        rejected.refresh_from_db()
        self.assertEqual(approved.approved_system, approved_system)
        self.assertEqual(rejected.status, rejected.Status.REJECTED)
        self.assertContains(response, "Skipped 2 suggestions")

    def test_catalog_failure_rolls_back_the_entire_selected_batch(self):
        accepted = self.suggestion("Will Roll Back")
        broken = self.suggestion("Broken Catalog System")
        original_save = RPGSystem.save

        def fail_broken_system(system, *args, **kwargs):
            if system.name == "Broken Catalog System":
                raise ValidationError("catalog failure")
            return original_save(system, *args, **kwargs)

        with patch("profiles.admin.RPGSystem.save", autospec=True, side_effect=fail_broken_system):
            response = self.accept(accepted, broken)
        accepted.refresh_from_db()
        broken.refresh_from_db()
        self.assertEqual(accepted.status, accepted.Status.PENDING)
        self.assertEqual(broken.status, broken.Status.PENDING)
        self.assertFalse(RPGSystem.objects.filter(name="Will Roll Back").exists())
        self.assertContains(response, "Could not accept selected suggestions")

    def test_action_is_only_available_to_staff_with_change_permission(self):
        self.suggestion("Visible Action")
        self.assertContains(self.client.get(self.url), "Accept selected suggestions and create RPG systems")
        viewer = User.objects.create_user(
            username="viewer", email="viewer@example.com", password="secret-pass", is_staff=True
        )
        viewer.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="profiles", codename="view_rpgsystemsuggestion"
            )
        )
        self.client.force_login(viewer)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Accept selected suggestions and create RPG systems")
        response = self.client.post(
            self.url,
            {"action": self.action_name, "_selected_action": [self.suggestion("Protected Action").pk]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            RPGSystemSuggestion.objects.filter(
                suggested_name="Protected Action", status=RPGSystemSuggestion.Status.PENDING
            ).exists()
        )

    def test_stale_manual_moderation_cannot_overwrite_bulk_approval(self):
        suggestion = self.suggestion("Concurrent Moderation")
        change_url = reverse("admin:profiles_rpgsystemsuggestion_change", args=[suggestion.pk])
        get_response = self.client.get(change_url)
        self.assertContains(get_response, 'name="expected_status" value="pending"')

        self.accept(suggestion)
        suggestion.refresh_from_db()
        approved_system = suggestion.approved_system
        response = self.client.post(
            change_url,
            {
                "submitted_by": self.submitter.pk,
                "suggested_name": suggestion.suggested_name,
                "reference_url": "",
                "notes": "",
                "status": RPGSystemSuggestion.Status.REJECTED,
                "approved_system": "",
                "expected_status": RPGSystemSuggestion.Status.PENDING,
                "_save": "Save",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "status changed while you were editing")
        suggestion.refresh_from_db()
        self.assertEqual(suggestion.status, suggestion.Status.APPROVED)
        self.assertEqual(suggestion.approved_system, approved_system)

    def test_private_draft_name_and_category_are_readonly_in_admin(self):
        draft = self.create_system("Private Draft", slug="readonly-private-draft", is_active=False)
        suggestion = RPGSystemSuggestion.objects.create(
            submitted_by=self.submitter,
            suggested_name="Private Draft",
            category=UserRPGPreference.Category.GM_AVAILABLE,
            suggested_system=draft,
        )
        response = self.client.get(
            reverse("admin:profiles_rpgsystemsuggestion_change", args=[suggestion.pk])
        )

        self.assertNotContains(response, 'name="suggested_name"')
        self.assertNotContains(response, 'name="category"')


class RPGPreferenceEndpointTests(RPGPreferenceTestMixin, TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="mira", email="mira@example.com", password="secret-pass"
        )
        self.other_user = User.objects.create_user(username="ash", email="ash@example.com")
        self.popular = self.create_system("Test Dragonbane", popularity=100)
        self.less_popular = self.create_system(
            "Test Forbidden Lands", popularity=20, original_name="Test Original Song"
        )
        RPGAlias.objects.create(system=self.less_popular, name="Unique Alias Classic")
        self.category = UserRPGPreference.Category.PLAYER_SEEKING_GROUP

    def test_endpoints_require_login(self):
        for method, url, data in (
            (self.client.get, reverse("profiles:rpg_system_search"), {"category": self.category}),
            (self.client.post, reverse("profiles:rpg_preference_update"), {}),
            (self.client.post, reverse("profiles:rpg_system_suggest"), {}),
        ):
            response = method(url, data)
            self.assertEqual(response.status_code, 302)

    def test_anonymous_and_expired_htmx_requests_redirect_the_full_page_to_login(self):
        endpoints = (
            ("get", reverse("profiles:rpg_system_search"), {"category": self.category}),
            ("post", reverse("profiles:rpg_preference_update"), {}),
            ("post", reverse("profiles:rpg_system_suggest"), {}),
        )

        for expired_session in (False, True):
            for method, url, data in endpoints:
                if expired_session:
                    self.client.force_login(self.user)
                    session = self.client.session
                    session.flush()
                response = getattr(self.client, method)(url, data, HTTP_HX_REQUEST="true")

                self.assertEqual(response.status_code, 200)
                login_redirect = urlsplit(response.headers["HX-Redirect"])
                self.assertEqual(login_redirect.path, reverse("login"))
                next_url = parse_qs(login_redirect.query)["next"][0]
                self.assertTrue(next_url.startswith(url))
                self.assertTrue(next_url.startswith("/"))
                self.assertFalse(next_url.startswith("//"))

    def test_search_matches_alias_and_original_name_and_ranks_relevance(self):
        exact = self.create_system("Unique Alias", popularity=1)
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("profiles:rpg_system_search"),
            {"q": "Unique Alias", "category": self.category},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["search_results"]), [exact, self.less_popular])
        original_name_response = self.client.get(
            reverse("profiles:rpg_system_search"),
            {"q": "Test Original", "category": self.category},
        )
        self.assertEqual(list(original_name_response.context["search_results"]), [self.less_popular])

    def test_blank_search_uses_popularity_and_excludes_selected_category_only(self):
        UserRPGPreference.objects.create(
            user=self.user,
            rpg_system=self.popular,
            category=self.category,
        )
        UserRPGPreference.objects.create(
            user=self.user,
            rpg_system=self.less_popular,
            category=UserRPGPreference.Category.GM_AVAILABLE,
        )
        self.client.force_login(self.user)

        response = self.client.get(
            reverse("profiles:rpg_system_search"), {"q": "", "category": self.category}
        )

        results = list(response.context["search_results"])
        self.assertNotIn(self.popular, results)
        self.assertIn(self.less_popular, results)

    def test_search_ties_use_curated_rank_after_popularity_with_null_last(self):
        most_popular = self.create_system(
            "Ordering Match Popular", popularity=90, curated_rank=999
        )
        curated_first = self.create_system(
            "Ordering Match Z", popularity=50, curated_rank=1
        )
        curated_second = self.create_system(
            "Ordering Match A", popularity=50, curated_rank=2
        )
        uncurated = self.create_system("Ordering Match Uncurated", popularity=50)
        expected = [most_popular, curated_first, curated_second, uncurated]
        self.client.force_login(self.user)

        for query in ("", "Ordering Match"):
            response = self.client.get(
                reverse("profiles:rpg_system_search"),
                {"q": query, "category": self.category},
            )
            result_ids = {system.pk for system in expected}
            ordered_test_systems = [
                system for system in response.context["search_results"] if system.pk in result_ids
            ]
            self.assertEqual(ordered_test_systems, expected)

    def test_search_excludes_inactive_systems_and_has_bounded_query_count(self):
        inactive = self.create_system("Retired Unique Game", popularity=1000, is_active=False)
        RPGAlias.objects.create(system=inactive, name="Unique Search Term")
        RPGAlias.objects.create(system=self.popular, name="Unique Search Term")
        self.client.force_login(self.user)

        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(
                reverse("profiles:rpg_system_search"),
                {"q": "Unique Search Term", "category": self.category},
            )

        self.assertEqual(list(response.context["search_results"]), [self.popular])
        self.assertLessEqual(len(queries), 6)

    def test_add_and_remove_are_idempotent_and_scoped_to_current_user(self):
        other_preference = UserRPGPreference.objects.create(
            user=self.other_user,
            rpg_system=self.popular,
            category=self.category,
        )
        self.client.force_login(self.user)
        url = reverse("profiles:rpg_preference_update")
        data = {"action": "add", "system_id": self.popular.pk, "category": self.category}

        for _attempt in range(2):
            self.assertEqual(self.client.post(url, data, HTTP_HX_REQUEST="true").status_code, 200)
        self.assertEqual(self.user.rpg_preferences.count(), 1)

        data["action"] = "remove"
        for _attempt in range(2):
            self.assertEqual(self.client.post(url, data, HTTP_HX_REQUEST="true").status_code, 200)
        self.assertFalse(self.user.rpg_preferences.exists())
        self.assertTrue(UserRPGPreference.objects.filter(pk=other_preference.pk).exists())

    def test_inactive_system_cannot_be_added_but_can_be_removed(self):
        inactive = self.create_system("Old Game", is_active=False)
        preference = UserRPGPreference.objects.create(
            user=self.user,
            rpg_system=inactive,
            category=self.category,
        )
        self.client.force_login(self.user)
        url = reverse("profiles:rpg_preference_update")
        data = {"action": "add", "system_id": inactive.pk, "category": self.category}

        response = self.client.post(url, data, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "not available")

        data["action"] = "remove"
        self.client.post(url, data, HTTP_HX_REQUEST="true")
        self.assertFalse(UserRPGPreference.objects.filter(pk=preference.pk).exists())

    def test_owner_can_reselect_only_own_pending_draft_in_its_category(self):
        draft = self.create_system("Private Re-select", slug="private-reselect", is_active=False)
        RPGSystemSuggestion.objects.create(
            submitted_by=self.user,
            suggested_name="Private Re-select",
            category=self.category,
            suggested_system=draft,
        )
        url = reverse("profiles:rpg_preference_update")
        self.client.force_login(self.user)
        data = {"action": "add", "system_id": draft.pk, "category": self.category}
        self.assertEqual(self.client.post(url, data, HTTP_HX_REQUEST="true").status_code, 200)
        self.assertTrue(UserRPGPreference.objects.filter(user=self.user, rpg_system=draft).exists())

        UserRPGPreference.objects.filter(user=self.user, rpg_system=draft).delete()
        wrong_category = UserRPGPreference.Category.GM_AVAILABLE
        response = self.client.post(
            url, {"action": "add", "system_id": draft.pk, "category": wrong_category}, HTTP_HX_REQUEST="true"
        )
        self.assertContains(response, "not available")
        self.client.force_login(self.other_user)
        response = self.client.post(url, data, HTTP_HX_REQUEST="true")
        self.assertContains(response, "not available")

    def test_non_htmx_success_redirects_and_invalid_input_returns_partial(self):
        self.client.force_login(self.user)
        url = reverse("profiles:rpg_preference_update")
        response = self.client.post(
            url,
            {"action": "add", "system_id": self.popular.pk, "category": self.category},
        )
        self.assertRedirects(response, reverse("profiles:edit"))

        response = self.client.post(url, {"action": "bad", "category": self.category})
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "profiles/partials/rpg_preference_category.html")

    def test_suggestion_is_validated_and_owned_by_current_user(self):
        self.client.force_login(self.user)
        url = reverse("profiles:rpg_system_suggest")
        invalid = self.client.post(url, {"suggested_name": " ", "reference_url": "not-a-url"})
        self.assertEqual(invalid.status_code, 200)
        self.assertFalse(RPGSystemSuggestion.objects.exists())

        response = self.client.post(
            url,
            {
                "suggested_name": "  Mythic Adventure  ",
                "reference_url": "https://example.com/game",
                "notes": "Please review",
                "category": self.category,
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        suggestion = RPGSystemSuggestion.objects.get()
        self.assertEqual(suggestion.submitted_by, self.user)
        self.assertEqual(suggestion.suggested_name, "Mythic Adventure")
        self.assertEqual(suggestion.status, RPGSystemSuggestion.Status.PENDING)
        self.assertEqual(suggestion.category, self.category)
        self.assertFalse(suggestion.suggested_system.is_active)
        self.assertTrue(
            UserRPGPreference.objects.filter(
                user=self.user, rpg_system=suggestion.suggested_system, category=self.category
            ).exists()
        )

    def test_htmx_suggestion_renders_editor_with_pending_preference_in_selected_category(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("profiles:rpg_system_suggest"),
            {
                "suggested_name": "Category Draft",
                "category": self.category,
            },
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "profiles/partials/rpg_preference_editor.html")
        self.assertContains(response, "Thank you. Your RPG system suggestion was submitted for review.")
        self.assertContains(response, 'id="rpg-preference-player_seeking_group"')
        self.assertContains(response, "Category Draft")
        self.assertContains(response, "Visible only to you until staff approve it.")
        selected_group = next(
            group for group in response.context["rpg_preference_groups"] if group["category"] == self.category
        )
        self.assertEqual(
            [preference.rpg_system.name for preference in selected_group["preferences"]],
            ["Category Draft"],
        )
        self.assertTrue(
            UserRPGPreference.objects.filter(
                user=self.user,
                category=self.category,
                rpg_system__name="Category Draft",
            ).exists()
        )

    def test_invalid_htmx_suggestion_renders_editor_with_existing_preferences_and_values(self):
        UserRPGPreference.objects.create(
            user=self.user,
            rpg_system=self.popular,
            category=self.category,
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("profiles:rpg_system_suggest"),
            {
                "suggested_name": "Invalid URL System",
                "reference_url": "not-a-url",
                "notes": "Keep these notes",
                "category": self.category,
            },
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "profiles/partials/rpg_preference_editor.html")
        self.assertContains(response, 'id="rpg-preference-player_seeking_group"')
        self.assertContains(response, self.popular.name)
        self.assertContains(response, "Enter a valid URL.")
        self.assertContains(response, "Invalid URL System")
        self.assertContains(response, "not-a-url")
        self.assertContains(response, "Keep these notes")
        self.assertContains(response, 'value="player_seeking_group" selected')

    def test_non_htmx_suggestion_success_redirects_to_profile_edit(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("profiles:rpg_system_suggest"),
            {"suggested_name": "Fallback System", "category": self.category},
        )

        self.assertRedirects(response, reverse("profiles:edit"))
        self.assertTrue(
            RPGSystemSuggestion.objects.filter(
                submitted_by=self.user, suggested_name="Fallback System"
            ).exists()
        )

    def test_staff_notification_header_failure_does_not_undo_submission(self):
        staff = User.objects.create_user(
            username="staff", email="staff@example.com", password="secret-pass", is_staff=True
        )
        self.client.force_login(self.user)
        with patch("profiles.services.EmailMultiAlternatives.send", side_effect=BadHeaderError("bad")):
            response = self.client.post(
                reverse("profiles:rpg_system_suggest"),
                {"suggested_name": "Notification Safe", "category": self.category},
                HTTP_HX_REQUEST="true",
            )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            RPGSystemSuggestion.objects.filter(submitted_by=self.user, suggested_name="Notification Safe").exists()
        )

    def test_post_endpoints_enforce_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)

        for url in (
            reverse("profiles:rpg_preference_update"),
            reverse("profiles:rpg_system_suggest"),
        ):
            self.assertEqual(client.post(url, {}).status_code, 403)


class RPGPreferenceProfileContextTests(RPGPreferenceTestMixin, TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="mira", email="mira@example.com", password="secret-pass", is_public=True
        )
        system = self.create_system("Test Mothership", popularity=50)
        self.preference = UserRPGPreference.objects.create(
            user=self.user,
            rpg_system=system,
            category=UserRPGPreference.Category.GM_AVAILABLE,
        )

    def test_private_edit_and_public_profiles_include_grouped_preferences(self):
        self.client.force_login(self.user)
        urls = (
            reverse("profiles:detail"),
            reverse("profiles:edit"),
            reverse("profiles:public_detail", kwargs={"username": self.user.username}),
        )

        for url in urls:
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            groups = response.context["rpg_preference_groups"]
            self.assertEqual(len(groups), 3)
            self.assertIn(
                self.preference,
                next(group for group in groups if group["category"] == "gm_available")["preferences"],
            )

    def test_private_public_profile_remains_hidden(self):
        self.user.is_public = False
        self.user.save(update_fields=["is_public"])

        response = self.client.get(
            reverse("profiles:public_detail", kwargs={"username": self.user.username})
        )

        self.assertEqual(response.status_code, 404)

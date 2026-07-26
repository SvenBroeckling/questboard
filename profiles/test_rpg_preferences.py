from importlib import import_module
from urllib.parse import parse_qs, urlsplit

from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from rpgs.models import RPGAlias, RPGSystem

from .models import RPGSystemSuggestion, User, UserRPGPreference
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
                "_save": "Save",
            },
        )

        self.assertEqual(response.status_code, 302)
        suggestion.refresh_from_db()
        self.assertEqual(suggestion.status, RPGSystemSuggestion.Status.APPROVED)
        self.assertEqual(suggestion.approved_system, self.system)
        self.assertEqual(suggestion.reviewed_by, self.user)
        self.assertIsNotNone(suggestion.reviewed_at)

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
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        suggestion = RPGSystemSuggestion.objects.get()
        self.assertEqual(suggestion.submitted_by, self.user)
        self.assertEqual(suggestion.suggested_name, "Mythic Adventure")
        self.assertEqual(suggestion.status, RPGSystemSuggestion.Status.PENDING)

    def test_non_htmx_suggestion_success_redirects_to_profile_edit(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("profiles:rpg_system_suggest"),
            {"suggested_name": "Fallback System"},
        )

        self.assertRedirects(response, reverse("profiles:edit"))
        self.assertTrue(
            RPGSystemSuggestion.objects.filter(
                submitted_by=self.user, suggested_name="Fallback System"
            ).exists()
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

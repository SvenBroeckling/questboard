from html.parser import HTMLParser

from django.template.loader import render_to_string
from django.test import TestCase
from django.urls import reverse

from rpgs.models import RPGSystem

from .models import RPGSystemSuggestion, User, UserRPGPreference


class _FormNestingParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.form_depth = 0
        self.nested_form = False

    def handle_starttag(self, tag, attrs):
        if tag == "form":
            self.nested_form = self.nested_form or self.form_depth > 0
            self.form_depth += 1

    def handle_endtag(self, tag):
        if tag == "form":
            self.form_depth -= 1


class RPGProfileUITests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
            is_public=True,
        )
        self.family = RPGSystem.objects.create(
            slug="quest-realms",
            name="Quest Realms",
            kind=RPGSystem.Kind.FAMILY,
            popularity_index=100,
        )
        self.preference = UserRPGPreference.objects.create(
            user=self.user,
            rpg_system=self.family,
            category=UserRPGPreference.Category.PLAYER_SEEKING_GROUP,
        )

    def test_edit_page_has_separate_accessible_htmx_preference_forms(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("profiles:edit"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "RPG preferences")
        self.assertContains(response, "Changes here are saved immediately")
        self.assertContains(response, 'hx-headers=\'{"X-CSRFToken":')
        self.assertContains(response, 'type="search"', count=3)
        self.assertContains(response, 'hx-trigger="input changed delay:300ms, search"', count=3)
        self.assertContains(response, 'hx-sync="this:replace"', count=3)
        # Three category search regions plus the global messages region in base.html.
        self.assertContains(response, 'aria-live="polite"', count=4)
        self.assertContains(response, self.family.name)
        self.assertContains(response, "Remove Quest Realms from")

        parser = _FormNestingParser()
        parser.feed(response.content.decode())
        self.assertFalse(parser.nested_form)

    def test_private_profile_displays_every_category_in_backend_order(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("profiles:detail"))

        groups = response.context["rpg_preference_groups"]
        self.assertEqual(
            [group["category"] for group in groups],
            list(UserRPGPreference.Category.values),
        )
        for group in groups:
            self.assertContains(response, group["label"])
        self.assertContains(response, self.family.name)
        self.assertContains(response, "No systems selected.", count=2)

    def test_profile_dashboard_uses_section_partials_and_renders_components(self):
        self.user.is_public = False
        self.user.save(update_fields=["is_public"])
        self.client.force_login(self.user)

        response = self.client.get(reverse("profiles:detail"))

        self.assertEqual(response.status_code, 200)
        for template_name in (
            "profiles/partials/dashboard_claimable_gathering_alert.html",
            "profiles/partials/dashboard_account_settings.html",
            "profiles/partials/dashboard_gatherings.html",
            "profiles/partials/dashboard_fellowship_activity.html",
            "profiles/partials/dashboard_fellowship_memberships.html",
            "profiles/partials/dashboard_rpg_preferences.html",
            "profiles/partials/dashboard_publish_profile_modal.html",
        ):
            self.assertTemplateUsed(response, template_name)

        for content in (
            "Account settings",
            "My gatherings",
            "No gatherings yet.",
            "Fellowship activity",
            "No Fellowship activity yet.",
            "My Fellowships",
            "You have not joined a Fellowship yet.",
            "RPG preferences",
            "publishProfileModal",
        ):
            self.assertContains(response, content)

    def test_public_profile_omits_empty_categories_and_has_empty_state(self):
        response = self.client.get(
            reverse("profiles:public_detail", kwargs={"username": self.user.username})
        )

        groups = response.context["rpg_preference_groups"]
        self.assertContains(response, groups[0]["label"])
        self.assertNotContains(response, groups[1]["label"])
        self.assertNotContains(response, groups[2]["label"])
        self.assertContains(response, self.family.name)

        self.preference.delete()
        response = self.client.get(
            reverse("profiles:public_detail", kwargs={"username": self.user.username})
        )
        self.assertContains(response, "No RPG preferences shared yet.")

    def test_owner_only_pending_system_has_an_accessible_private_marker(self):
        draft = RPGSystem.objects.create(
            slug="unreleased-realms",
            name="Unreleased Realms",
            kind=RPGSystem.Kind.FAMILY,
            is_active=False,
        )
        RPGSystemSuggestion.objects.create(
            submitted_by=self.user,
            suggested_name=draft.name,
            category=UserRPGPreference.Category.GM_AVAILABLE,
            suggested_system=draft,
        )
        UserRPGPreference.objects.create(
            user=self.user,
            rpg_system=draft,
            category=UserRPGPreference.Category.GM_AVAILABLE,
        )

        self.client.force_login(self.user)
        private_response = self.client.get(reverse("profiles:detail"))
        edit_response = self.client.get(reverse("profiles:edit"))
        public_response = self.client.get(
            reverse("profiles:public_detail", kwargs={"username": self.user.username})
        )

        self.assertContains(private_response, draft.name)
        self.assertContains(private_response, "qb-rpg-pending-marker")
        self.assertContains(private_response, "Visible only to you until staff approve it.")
        self.assertContains(edit_response, "qb-rpg-pending-marker")
        self.assertNotContains(public_response, draft.name)
        self.assertNotContains(public_response, "qb-rpg-pending-marker")

    def test_preference_editor_refresh_includes_pending_draft_and_success_status(self):
        draft = RPGSystem.objects.create(
            slug="new-realms",
            name="New Realms",
            kind=RPGSystem.Kind.FAMILY,
            is_active=False,
        )
        UserRPGPreference.objects.create(
            user=self.user,
            rpg_system=draft,
            category=UserRPGPreference.Category.GM_AVAILABLE,
        )
        RPGSystemSuggestion.objects.create(
            submitted_by=self.user,
            suggested_name=draft.name,
            category=UserRPGPreference.Category.GM_AVAILABLE,
            suggested_system=draft,
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("profiles:edit"))

        html = render_to_string(
            "profiles/partials/rpg_preference_editor.html",
            {
                "rpg_preference_groups": response.context["rpg_preference_groups"],
                "success": "Submitted.",
                "csrf_token": "editor-csrf-token",
            },
        )

        self.assertIn('id="rpg-preference-editor"', html)
        self.assertIn(draft.name, html)
        self.assertIn(
            'name="csrfmiddlewaretoken" value="editor-csrf-token"',
            html,
        )
        self.assertIn('role="status">Submitted.</div>', html)
        self.assertIn('hx-target="#rpg-preference-editor"', html)
        self.assertIn('hx-swap="outerHTML"', html)

    def test_active_system_tags_do_not_have_pending_marker(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("profiles:detail"))

        self.assertNotContains(response, "qb-rpg-pending-marker")

    def test_search_result_partial_uses_native_list_and_labelled_add_button(self):
        edition = RPGSystem.objects.create(
            slug="quest-realms-second-edition",
            name="Quest Realms Second Edition",
            kind=RPGSystem.Kind.EDITION,
            parent=self.family,
        )
        html = render_to_string(
            "profiles/partials/rpg_search_results.html",
            {
                "category": UserRPGPreference.Category.PLAYER_SEEKING_GROUP,
                "category_label": "Looking for a group as Player",
                "query": "quest",
                "search_results": [self.family, edition],
                "error": None,
            },
        )

        self.assertIn("<ul", html)
        self.assertIn("System family", html)
        self.assertIn("Edition · Quest Realms", html)
        self.assertIn("2 systems found.", html)
        self.assertIn("Add Quest Realms to Looking for a group as Player", html)
        self.assertIn('hx-disabled-elt="this"', html)

    def test_blank_search_renders_popular_discovery_but_initial_include_is_empty(self):
        context = {
            "category": UserRPGPreference.Category.PLAYER_SEEKING_GROUP,
            "category_label": UserRPGPreference.Category.PLAYER_SEEKING_GROUP.label,
            "query": "",
            "search_results": [self.family],
            "error": None,
        }

        discovery_html = render_to_string(
            "profiles/partials/rpg_search_results.html", context
        )
        initial_html = render_to_string(
            "profiles/partials/rpg_search_results.html",
            {
                "category": context["category"],
                "category_label": context["category_label"],
            },
        )
        empty_discovery_html = render_to_string(
            "profiles/partials/rpg_search_results.html",
            {**context, "search_results": []},
        )

        self.assertIn(self.family.name, discovery_html)
        self.assertIn("1 system found.", discovery_html)
        self.assertIn("0 systems found.", empty_discovery_html)
        self.assertIn("No matching systems found.", empty_discovery_html)
        self.assertNotIn("<ul", initial_html)
        self.assertNotIn("No matching systems found.", initial_html)

    def test_category_partial_uses_the_supplied_backend_label(self):
        html = render_to_string(
            "profiles/partials/rpg_preference_category.html",
            {
                "category": UserRPGPreference.Category.PLAYER_SEEKING_GROUP,
                "category_label": "Backend category label",
                "preferences": [self.preference],
            },
        )

        self.assertIn(">Backend category label</h3>", html)
        self.assertIn("Remove Quest Realms from Backend category label", html)

    def test_suggestion_partial_is_compact_htmx_form_with_native_labels(self):
        html = render_to_string(
            "profiles/partials/rpg_suggestion_form.html",
            {
                "category": UserRPGPreference.Category.GM_AVAILABLE,
                "suggestion_categories": [
                    {
                        "value": UserRPGPreference.Category.GM_AVAILABLE,
                        "label": "Backend GM label",
                    }
                ],
            },
        )

        self.assertIn("Can’t find your system?", html)
        self.assertIn(reverse("profiles:rpg_system_suggest"), html)
        self.assertIn('name="suggested_name"', html)
        self.assertIn('name="category" required', html)
        self.assertIn('value="gm_available" selected', html)
        self.assertIn(">Backend GM label</option>", html)
        self.assertIn('name="reference_url"', html)
        self.assertIn('name="notes"', html)
        self.assertIn('role="status"', render_to_string(
            "profiles/partials/rpg_suggestion_form.html", {"success": "Submitted."}
        ))

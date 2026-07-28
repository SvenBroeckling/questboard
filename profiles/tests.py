from datetime import timedelta

from django.core import mail

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from gatherings.models import Gathering, Participation
from fellowships.models import Fellowship, FellowshipActivity

from .forms import EmailChangeForm, ProfileForm, QuestBoardRegistrationForm
from .models import User


class ProfileFormTests(TestCase):
    def test_display_name_falls_back_from_legacy_placeholder(self):
        user = User.objects.create_user(
            username="comradin",
            email="comradin@example.com",
            password="secret-pass",
        )

        self.assertEqual(user.display_name, "comradin")

    def test_registration_form_includes_name(self):
        form = QuestBoardRegistrationForm()

        self.assertIn("name", form.fields)

    def test_profile_form_includes_name(self):
        form = ProfileForm()

        self.assertIn("name", form.fields)

    def test_profile_form_does_not_include_nickname(self):
        form = ProfileForm()

        self.assertNotIn("nickname", form.fields)

    def test_profile_form_does_not_include_discord_webhook(self):
        form = ProfileForm()

        self.assertNotIn("discord_webhook", form.fields)

    def test_profile_form_includes_public_visibility(self):
        form = ProfileForm()

        self.assertIn("is_public", form.fields)

    def test_profile_form_does_not_include_email(self):
        form = ProfileForm()

        self.assertNotIn("email", form.fields)

    def test_email_change_form_rejects_existing_email(self):
        user = User.objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        User.objects.create_user(
            username="ash",
            email="ash@example.com",
            password="secret-pass",
        )

        form = EmailChangeForm({"email": "ash@example.com"}, user=user)

        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ProfileAccountViewTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )

    def test_login_page_links_to_password_reset(self):
        response = self.client.get(reverse("login"))

        self.assertContains(response, reverse("password_reset"))
        self.assertContains(response, "Forgot your password?")

    def test_profile_links_to_email_and_password_change(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("profiles:detail"))

        self.assertContains(response, reverse("profiles:email_change"))
        self.assertContains(response, reverse("profiles:password_change"))
        self.assertContains(response, 'data-bs-toggle="dropdown"')
        self.assertContains(response, 'btn btn-link link-secondary fw-semibold p-0')

    def test_user_menu_shows_open_and_upcoming_confirmed_gatherings_and_fellowships_with_images(self):
        fellowship = Fellowship.create_for_user(user=self.user, name="Lantern Company")
        open_gathering = Gathering.objects.create(
            creator=self.user,
            fellowship=fellowship,
            gm_name="Mira",
            game_system="Dungeons & Dragons",
            session_name="The Sunken Library",
            minimum_players=2,
            status=Gathering.Status.OPEN,
        )
        closed_gathering = Gathering.objects.create(
            creator=self.user,
            gm_name="Mira",
            game_system="Dungeons & Dragons",
            session_name="A Finished Quest",
            minimum_players=2,
            status=Gathering.Status.CONFIRMED,
            gathering_day=timezone.localdate() + timedelta(days=7),
        )
        other_fellowship = Fellowship.create_for_user(
            user=User.objects.create_user(username="ash", password="secret-pass"), name="Hidden Hand"
        )
        self.client.force_login(self.user)

        response = self.client.get(reverse("base:landing"))

        self.assertContains(response, "Gatherings")
        self.assertContains(response, "The Sunken Library")
        self.assertContains(response, open_gathering.public_url())
        self.assertContains(response, "A Finished Quest")
        self.assertContains(response, closed_gathering.public_url())
        self.assertContains(response, "My Fellowships")
        self.assertContains(response, fellowship.get_absolute_url())
        self.assertNotContains(response, other_fellowship.get_absolute_url())

    def test_profile_public_action_uses_link_styling(self):
        self.user.is_public = True
        self.user.save(update_fields=["is_public"])
        self.client.force_login(self.user)

        response = self.client.get(reverse("profiles:detail"))

        self.assertContains(response, 'class="link-secondary fw-semibold"')

    def test_public_profile_is_only_available_when_enabled(self):
        private_response = self.client.get(reverse("profiles:public_detail", kwargs={"username": self.user.username}))
        self.assertEqual(private_response.status_code, 404)

        self.user.is_public = True
        self.user.description = "Game master and map collector"
        self.user.save(update_fields=["is_public", "description"])
        response = self.client.get(reverse("profiles:public_detail", kwargs={"username": self.user.username}))

        self.assertContains(response, self.user.display_name)
        self.assertContains(response, self.user.description)

    def test_public_profile_uses_generic_avatar_when_none_is_uploaded(self):
        self.user.is_public = True
        self.user.save(update_fields=["is_public"])

        response = self.client.get(reverse("profiles:public_detail", kwargs={"username": self.user.username}))

        self.assertContains(response, "/static/img/default-avatar.svg")

    def test_public_profile_shows_settings_hint_to_its_owner(self):
        self.user.is_public = True
        self.user.save(update_fields=["is_public"])
        self.client.force_login(self.user)

        response = self.client.get(reverse("profiles:public_detail", kwargs={"username": self.user.username}))

        self.assertContains(response, "You're viewing your public profile.")
        self.assertContains(response, reverse("profiles:detail"))

    def test_profile_owner_can_enable_public_visibility(self):
        self.client.force_login(self.user)
        response = self.client.post(
            reverse("profiles:edit"),
            {
                "name": self.user.name,
                "location": self.user.location,
                "description": self.user.description,
                "is_public": "on",
                "notify_by_email": "on",
                "remind_before_deadline": "on",
                "remind_before_gathering": "on",
            },
        )

        self.assertRedirects(response, reverse("profiles:detail"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_public)

    def test_private_profile_link_opens_publish_confirmation(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse("profiles:detail"))

        self.assertContains(response, 'data-bs-target="#publishProfileModal"')
        self.assertContains(response, reverse("profiles:publish"))
        self.assertContains(response, "Your profile is private")

    def test_publish_private_profile_redirects_to_public_profile(self):
        self.client.force_login(self.user)

        response = self.client.post(reverse("profiles:publish"))

        self.user.refresh_from_db()
        self.assertTrue(self.user.is_public)
        self.assertRedirects(
            response,
            reverse("profiles:public_detail", kwargs={"username": self.user.username}),
        )

    def test_profile_lists_owned_and_attending_gatherings_together(self):
        creator = User.objects.create_user(username="ash", password="secret-pass")
        own_gathering = Gathering.objects.create(
            creator=self.user,
            game_system="Dragonbane",
            session_name="My Gathering",
            minimum_players=2,
        )
        attending_gathering = Gathering.objects.create(
            creator=creator,
            game_system="Mothership",
            session_name="Attending Gathering",
            minimum_players=2,
            status=Gathering.Status.CONFIRMED,
        )
        scheduling_gathering = Gathering.objects.create(
            creator=creator,
            game_system="Mothership",
            session_name="Scheduling Gathering",
            minimum_players=2,
            status=Gathering.Status.SCHEDULING,
        )
        Participation.objects.create(
            gathering=attending_gathering,
            user=self.user,
            nickname="Mira",
        )
        Participation.objects.create(
            gathering=scheduling_gathering,
            user=self.user,
            nickname="Mira the Second",
        )

        self.client.force_login(self.user)
        response = self.client.get(reverse("profiles:detail"))

        self.assertContains(response, "My gatherings")
        self.assertContains(response, own_gathering.admin_url())
        self.assertContains(response, attending_gathering.public_url())
        self.assertNotContains(response, attending_gathering.admin_url())
        self.assertContains(response, "Created by you")
        self.assertContains(response, "You are attending")
        self.assertContains(response, scheduling_gathering.public_url())
        self.assertContains(response, "Confirmed")
        self.assertContains(response, "Scheduling")
        self.assertContains(response, "text-bg-success")
        self.assertContains(response, "text-bg-info")

    def test_profile_lists_the_users_fellowships(self):
        fellowship = Fellowship.create_for_user(user=self.user, name="The Silver Compass")
        other_user = User.objects.create_user(username="ash", password="secret-pass")
        other_fellowship = Fellowship.create_for_user(user=other_user, name="The Obsidian Lantern")

        self.client.force_login(self.user)
        response = self.client.get(reverse("profiles:detail"))

        self.assertContains(response, "My Fellowships")
        self.assertContains(response, fellowship.name)
        self.assertContains(response, fellowship.get_absolute_url())
        self.assertContains(response, "Admin")
        self.assertNotContains(response, other_fellowship.name)

    def test_profile_activity_feed_loads_more_with_htmx(self):
        fellowship = Fellowship.create_for_user(user=self.user, name="The Silver Compass")
        for number in range(1, 7):
            actor = User.objects.create_user(
                username=f"actor-{number}",
                email=f"actor-{number}@example.com",
                password="secret-pass",
            )
            FellowshipActivity.objects.create(
                fellowship=fellowship,
                actor=actor,
                event=FellowshipActivity.Event.MEMBER_JOINED,
                created_at=timezone.now() + timedelta(minutes=number),
            )

        self.client.force_login(self.user)
        dashboard_response = self.client.get(reverse("profiles:detail"))
        page_two_response = self.client.get(
            reverse("profiles:fellowship_activity"), {"page": 2}, HTTP_HX_REQUEST="true"
        )

        self.assertEqual(dashboard_response.context["fellowship_activity_page"].number, 1)
        self.assertContains(dashboard_response, "actor-6")
        self.assertNotContains(dashboard_response, "actor-1")
        self.assertContains(
            dashboard_response,
            f'hx-get="{reverse("profiles:fellowship_activity")}?page=2"',
        )
        self.assertContains(dashboard_response, 'hx-target="#fellowship-activity-pager"')
        self.assertTemplateUsed(page_two_response, "profiles/partials/fellowship_activity_feed.html")
        self.assertContains(page_two_response, "actor-1")
        self.assertNotContains(page_two_response, "actor-6")
        self.assertNotContains(page_two_response, "Show more activity")

    def test_email_change_requires_confirmation_from_new_address(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("profiles:email_change"),
            {"email": "new@example.com"},
            follow=True,
        )

        self.assertRedirects(response, reverse("profiles:detail"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "mira@example.com")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["new@example.com"])
        self.assertEqual(mail.outbox[0].alternatives[0].mimetype, "text/html")
        self.assertIn("Confirm email address", mail.outbox[0].alternatives[0].content)

        confirmation_url = next(
            line
            for line in mail.outbox[0].body.splitlines()
            if "/profile/email/confirm/" in line
        )
        response = self.client.get(confirmation_url, follow=True)

        self.assertRedirects(response, reverse("profiles:detail"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")

    def test_email_change_confirmation_rejects_address_claimed_after_request(self):
        self.client.force_login(self.user)
        self.client.post(reverse("profiles:email_change"), {"email": "new@example.com"})
        confirmation_url = next(
            line
            for line in mail.outbox[0].body.splitlines()
            if "/profile/email/confirm/" in line
        )
        User.objects.create_user(
            username="ash",
            email="new@example.com",
            password="secret-pass",
        )

        response = self.client.get(confirmation_url, follow=True)

        self.assertRedirects(response, reverse("profiles:detail"))
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "mira@example.com")

    def test_password_change_updates_password(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse("profiles:password_change"),
            {
                "old_password": "secret-pass",
                "new_password1": "better-secret-pass",
                "new_password2": "better-secret-pass",
            },
            follow=True,
        )

        self.assertRedirects(response, reverse("profiles:password_change_done"))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("better-secret-pass"))

    def test_password_reset_email_has_html_alternative(self):
        response = self.client.post(reverse("password_reset"), {"email": self.user.email})

        self.assertRedirects(response, reverse("password_reset_done"))
        self.assertEqual(mail.outbox[0].alternatives[0].mimetype, "text/html")
        self.assertIn("Reset password", mail.outbox[0].alternatives[0].content)

from datetime import timedelta
from unittest.mock import Mock, patch

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from fellowships.models import Fellowship, FellowshipMembership

from ..forms import GatheringAdminDiscordForm
from ..models import Gathering
from .utils import FELLOWSHIP_WEBHOOK, FellowshipPollFixtures


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", ADMINS=[])
class FellowshipPollCreateTests(FellowshipPollFixtures, TestCase):
    @patch("gatherings.services.requests.post")
    def test_gm_creates_prefilled_poll_posted_to_fellowship_discord_and_mailed_to_members(self, post):
        post.return_value = Mock()
        quiet = FellowshipMembership.objects.create(
            fellowship=self.fellowship,
            user=type(self.gm).objects.create_user(
                username="quiet", email="quiet@example.com", password="pw", notify_by_email=False
            ),
        ).user
        day = self.first_day.isoformat()
        self.client.force_login(self.gm)

        response = self.client.get(
            reverse("gatherings:schedule_create"),
            {"fellowship": self.fellowship.pk, "date": [day, "not-a-date", day]},
        )

        self.assertEqual(response.context["form"].initial["fellowship"], str(self.fellowship.pk))
        self.assertIn("post_to_discord", response.context["form"].fields)
        self.assertEqual(response.context["suggestion_formset"].initial, [{"date": self.first_day}])

        response = self.client.post(
            reverse("gatherings:schedule_create"),
            {
                "session_name": "Tomb",
                "fellowship": self.fellowship.pk,
                "post_to_discord": "on",
                "suggestions-TOTAL_FORMS": "2",
                "suggestions-INITIAL_FORMS": "0",
                "suggestions-MIN_NUM_FORMS": "1",
                "suggestions-MAX_NUM_FORMS": "1000",
                "suggestions-0-date": day,
                "suggestions-1-date": (self.first_day + timedelta(days=2)).isoformat(),
                "suggestions-1-time": "19:30",
            },
        )

        gathering = Gathering.objects.get(session_name="Tomb")
        self.assertRedirects(response, gathering.public_url())
        self.assertTrue(gathering.post_to_discord)
        self.assertEqual(gathering.discord_webhook, "")
        self.assertEqual(post.call_args.args[0], FELLOWSHIP_WEBHOOK)
        embed = post.call_args.kwargs["json"]["embeds"][0]
        self.assertEqual(embed["title"], "New date poll")
        dates_field = next(field for field in embed["fields"] if field["name"] == "Suggested dates")
        self.assertEqual(len(dates_field["value"].splitlines()), 2)
        self.assertEqual([message.to for message in mail.outbox], [[self.player.email]])
        self.assertNotIn(quiet.email, mail.outbox[0].to)
        self.assertIn(gathering.public_url(), mail.outbox[0].body)

    def test_discord_option_needs_a_fellowship_with_webhook(self):
        Fellowship.objects.filter(pk=self.fellowship.pk).update(discord_webhook="")
        self.client.force_login(self.gm)

        response = self.client.get(reverse("gatherings:schedule_create"))

        self.assertNotIn("post_to_discord", response.context["form"].fields)

    @patch("gatherings.services.requests.post")
    def test_admin_page_announces_through_the_fellowship_webhook_without_revealing_it(self, post):
        post.return_value = Mock()
        form = GatheringAdminDiscordForm(data={"post_to_discord": "on"}, instance=self.poll)
        self.assertTrue(form.is_valid(), form.errors)

        self.client.force_login(self.gm)
        response = self.client.get(self.poll.public_url())
        self.assertContains(response, 'value="announce_discord"')
        self.assertNotContains(response, "fellowship-secret")

        self.client.post(self.poll.public_url(), {"action": "announce_discord", "post_to_discord": "on"})

        self.assertEqual(post.call_args.args[0], FELLOWSHIP_WEBHOOK)
        self.poll.refresh_from_db()
        self.assertEqual(self.poll.discord_webhook, "")

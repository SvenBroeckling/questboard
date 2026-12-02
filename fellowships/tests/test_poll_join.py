from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from gatherings.models import Gathering

from ..models import Fellowship, FellowshipAccessRequest, FellowshipActivity, FellowshipMembership

WEBHOOK = "https://discord.com/api/webhooks/123/secret-token"


class FellowshipPollJoinTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.admin = user_model.objects.create_user(username="mira", email="mira@example.com", password="pw")
        cls.visitor = user_model.objects.create_user(username="vale", email="vale@example.com", password="pw")
        cls.fellowship = Fellowship.create_for_user(user=cls.admin, name="Lantern Company")
        cls.poll = cls.make_poll(cls.fellowship)

    @staticmethod
    def make_poll(fellowship, status=Gathering.Status.SCHEDULING):
        return Gathering.objects.create(
            fellowship=fellowship, session_name="Crypt", game_system="Custom RPG", minimum_players=1, status=status
        )

    def join(self, gathering=None, **data):
        gathering = gathering or self.poll
        return self.client.post(
            reverse("fellowships:join", kwargs={"slug": self.fellowship.slug}),
            {"gathering": gathering.public_hash, **data},
        )

    def test_admin_saves_discord_settings_and_members_never_see_the_webhook(self):
        member = get_user_model().objects.create_user(username="ash", email="ash@example.com", password="pw")
        FellowshipMembership.objects.create(
            fellowship=self.fellowship, user=member, membership_type=FellowshipMembership.Type.GM
        )
        manage_url = reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk})
        self.client.force_login(self.admin)

        response = self.client.post(
            manage_url,
            {"action": "save_discord", "discord_webhook": WEBHOOK, "poll_links_admit_members": "on"},
        )

        self.assertRedirects(response, manage_url)
        self.fellowship.refresh_from_db()
        self.assertEqual(self.fellowship.discord_webhook, WEBHOOK)
        self.assertTrue(self.fellowship.poll_links_admit_members)

        self.client.force_login(member)
        self.assertEqual(self.client.post(manage_url, {"action": "save_discord"}).status_code, 404)
        self.assertNotContains(self.client.get(self.fellowship.get_absolute_url()), "secret-token")

    def test_open_poll_link_admits_a_logged_in_user_as_player(self):
        Fellowship.objects.filter(pk=self.fellowship.pk).update(poll_links_admit_members=True)
        FellowshipAccessRequest.objects.create(fellowship=self.fellowship, user=self.visitor)
        self.client.force_login(self.visitor)

        response = self.join(next="https://evil.example/")

        self.assertRedirects(response, self.poll.public_url())
        membership = FellowshipMembership.objects.get(fellowship=self.fellowship, user=self.visitor)
        self.assertEqual(membership.membership_type, FellowshipMembership.Type.PLAYER)
        self.assertEqual(
            FellowshipAccessRequest.objects.get(fellowship=self.fellowship, user=self.visitor).status,
            FellowshipAccessRequest.Status.APPROVED,
        )
        self.assertTrue(
            FellowshipActivity.objects.filter(
                fellowship=self.fellowship,
                event=FellowshipActivity.Event.MEMBER_JOINED,
                actor=self.visitor,
                gathering=self.poll,
            ).exists()
        )

    def test_poll_link_admits_nobody_unless_every_condition_holds(self):
        other_fellowship = Fellowship.create_for_user(user=self.admin, name="Other Company")
        cases = {
            "setting off": ({"poll_links_admit_members": False}, self.poll),
            "closed fellowship": ({"closed_at": timezone.now()}, self.poll),
            "poll of another fellowship": ({}, self.make_poll(other_fellowship)),
            "date already picked": ({}, self.make_poll(self.fellowship, status=Gathering.Status.CONFIRMED)),
        }
        self.client.force_login(self.visitor)
        for label, (fellowship_changes, gathering) in cases.items():
            with self.subTest(label):
                Fellowship.objects.filter(pk=self.fellowship.pk).update(
                    **{"poll_links_admit_members": True, "closed_at": None, **fellowship_changes}
                )
                self.assertEqual(self.join(gathering).status_code, 404)
        self.assertFalse(FellowshipMembership.objects.filter(user=self.visitor).exists())

        Fellowship.objects.filter(pk=self.fellowship.pk).update(poll_links_admit_members=True, closed_at=None)
        join_url = reverse("fellowships:join", kwargs={"slug": self.fellowship.slug})
        self.assertEqual(self.client.get(join_url, {"gathering": self.poll.public_hash}).status_code, 405)
        self.client.logout()
        self.assertRedirects(
            self.join(),
            f"{reverse('login')}?next={self.poll.public_url()}",
            fetch_redirect_response=False,
        )

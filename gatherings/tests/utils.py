from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone

from fellowships.models import Fellowship, FellowshipMembership

from ..models import Gathering

FELLOWSHIP_WEBHOOK = "https://discord.com/api/webhooks/123/fellowship-secret"


class FellowshipPollFixtures:
    """A Fellowship with an admin (the GM), a player, an outsider and one open date poll.

    The poll does not post to Discord; tests that want it set ``post_to_discord`` and patch requests.
    """

    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.gm = user_model.objects.create_user(username="mira", email="mira@example.com", password="pw")
        cls.player = user_model.objects.create_user(username="ash", email="ash@example.com", password="pw")
        cls.outsider = user_model.objects.create_user(username="vale", email="vale@example.com", password="pw")
        cls.fellowship = Fellowship.create_for_user(
            user=cls.gm, name="Lantern Company", discord_webhook=FELLOWSHIP_WEBHOOK
        )
        FellowshipMembership.objects.create(
            fellowship=cls.fellowship, user=cls.player, membership_type=FellowshipMembership.Type.PLAYER
        )
        cls.poll = Gathering.objects.create(
            fellowship=cls.fellowship,
            creator=cls.gm,
            gm_name="mira",
            session_name="Crypt",
            game_system="Custom RPG",
            minimum_players=1,
            status=Gathering.Status.SCHEDULING,
        )
        cls.first_day = timezone.localdate() + timedelta(days=7)
        cls.first = cls.poll.date_suggestions.create(date=cls.first_day)
        cls.second = cls.poll.date_suggestions.create(date=cls.first_day + timedelta(days=1))

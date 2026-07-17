from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from gatherings.models import Gathering, Participation


class LandingViewTests(TestCase):
    def test_guest_sees_registration_prompt(self):
        response = self.client.get(reverse("base:landing"))

        self.assertContains(response, "Registration is optional")
        self.assertNotIn("next_sessions", response.context)

    def test_authenticated_user_sees_own_upcoming_sessions(self):
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        other_user = get_user_model().objects.create_user(
            username="ash",
            email="ash@example.com",
            password="secret-pass",
        )
        visible_gathering = Gathering.objects.create(
            creator=user,
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=7),
            registration_deadline=timezone.now() + timedelta(days=3),
            minimum_players=2,
        )
        Gathering.objects.create(
            creator=other_user,
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=8),
            registration_deadline=timezone.now() + timedelta(days=4),
            minimum_players=2,
        )
        Gathering.objects.create(
            creator=user,
            game_system="Mausritter",
            session_name="Old Session",
            gathering_date=timezone.now() - timedelta(days=1),
            registration_deadline=timezone.now() - timedelta(days=2),
            minimum_players=2,
        )

        self.client.force_login(user)
        response = self.client.get(reverse("base:landing"))

        self.assertContains(response, visible_gathering.session_name)
        self.assertContains(response, visible_gathering.admin_url())
        self.assertContains(response, "Organizing")
        self.assertNotContains(response, "Cold Orbit")
        self.assertNotContains(response, "Old Session")

    def test_authenticated_user_sees_attending_upcoming_sessions(self):
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        creator = get_user_model().objects.create_user(
            username="ash",
            email="ash@example.com",
            password="secret-pass",
        )
        gathering = Gathering.objects.create(
            creator=creator,
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=7),
            registration_deadline=timezone.now() + timedelta(days=3),
            minimum_players=2,
        )
        Participation.objects.create(gathering=gathering, user=user, nickname="Mira")

        self.client.force_login(user)
        response = self.client.get(reverse("base:landing"))

        self.assertContains(response, gathering.session_name)
        self.assertContains(response, gathering.public_url())
        self.assertContains(response, "Attending")
        self.assertNotContains(response, gathering.admin_url())

# Create your tests here.

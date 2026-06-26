from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Gathering
from .tasks import process_registration_deadlines


@override_settings(CELERY_TASK_ALWAYS_EAGER=True)
class GatheringWorkflowTests(TestCase):
    def test_anonymous_creator_gets_public_and_admin_links(self):
        response = self.client.post(
            reverse("gatherings:create"),
            {
                "game_system": "Dungeons & Dragons",
                "campaign": "Storm Keep",
                "gathering_date": (timezone.now() + timedelta(days=10)).strftime("%Y-%m-%dT%H:%M"),
                "registration_deadline": (timezone.now() + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M"),
                "minimum_players": 3,
                "location": "The old tavern",
            },
        )

        gathering = Gathering.objects.get()
        self.assertRedirects(response, reverse("gatherings:created", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertIn(gathering.pk, self.client.session["claimable_gathering_ids"])
        self.assertTrue(gathering.public_hash)
        self.assertTrue(gathering.admin_hash)

    def test_anonymous_participant_requires_email_for_notifications(self):
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            campaign="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
        )

        response = self.client.post(
            reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}),
            {"nickname": "Mira", "notifications_enabled": "on"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Email is required")
        self.assertEqual(gathering.participations.count(), 0)

    def test_deadline_task_confirms_when_minimum_is_met(self):
        gathering = Gathering.objects.create(
            game_system="Mothership",
            campaign="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=5),
            registration_deadline=timezone.now() - timedelta(minutes=1),
            minimum_players=1,
        )
        gathering.participations.create(nickname="Ash")

        process_registration_deadlines()

        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.CONFIRMED)

# Create your tests here.

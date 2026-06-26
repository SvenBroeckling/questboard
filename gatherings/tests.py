from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Gathering
from .tasks import process_registration_deadlines


@override_settings(CELERY_TASK_ALWAYS_EAGER=True)
class GatheringWorkflowTests(TestCase):
    def test_anonymous_creator_gets_public_and_admin_links(self):
        gathering_date = (timezone.localtime(timezone.now()) + timedelta(days=10)).replace(second=0, microsecond=0)

        response = self.client.post(
            reverse("gatherings:create"),
            {
                "campaign": "Storm Keep",
                "gathering_date_day": gathering_date.strftime("%Y-%m-%d"),
                "gathering_time": gathering_date.strftime("%H:%M"),
            },
        )

        gathering = Gathering.objects.get()
        self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertIn(gathering.pk, self.client.session["claimable_gathering_ids"])
        self.assertTrue(gathering.public_hash)
        self.assertTrue(gathering.admin_hash)
        self.assertEqual(gathering.game_system, "Custom RPG")
        self.assertEqual(gathering.minimum_players, 4)
        self.assertEqual(gathering.registration_deadline, gathering.gathering_date - timedelta(days=3))
        admin_response = self.client.get(reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertContains(admin_response, gathering.full_public_url(admin_response.wsgi_request))
        self.assertContains(admin_response, gathering.full_admin_url(admin_response.wsgi_request))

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

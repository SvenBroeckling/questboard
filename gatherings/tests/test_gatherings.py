import shutil
import tempfile
from datetime import time, timedelta
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation

from fellowships.models import Fellowship, FellowshipActivity, FellowshipMembership

from ..forms import GatheringAdminDiscordForm, GatheringAdminSettingsForm, GatheringCreateForm
from ..models import Gathering, NotificationEvent, SchedulingDateSelection
from ..services import NotificationService
from ..tasks import process_registration_deadlines, send_due_reminders
from ..validators import validate_discord_webhook
from ..views import GatheringAdminView


@override_settings(CELERY_TASK_ALWAYS_EAGER=True)
class GatheringWorkflowTests(TestCase):
    def _admin_form_data(self, gathering, **overrides):
        data = {
            "gm_name": gathering.gm_name,
            "game_system": gathering.game_system,
            "session_name": gathering.session_name,
            "gathering_day": gathering.gathering_day.strftime("%Y-%m-%d"),
            "gathering_time": gathering.gathering_time.strftime("%H:%M") if gathering.gathering_time else "",
            "registration_deadline_day": (
                timezone.localtime(gathering.registration_deadline).strftime("%Y-%m-%d")
                if gathering.registration_deadline
                else ""
            ),
            "registration_deadline_time": (
                timezone.localtime(gathering.registration_deadline).strftime("%H:%M")
                if gathering.registration_deadline
                else ""
            ),
            "minimum_players": gathering.minimum_players,
            "maximum_players": gathering.maximum_players or "",
            "location": gathering.location,
            "discord_webhook": gathering.discord_webhook,
            "status": gathering.status,
        }
        if gathering.post_to_discord:
            data["post_to_discord"] = "on"
        if gathering.discord_notify_participant_joined:
            data["discord_notify_participant_joined"] = "on"
        if gathering.discord_notify_participant_left:
            data["discord_notify_participant_left"] = "on"
        if gathering.discord_notify_deadline:
            data["discord_notify_deadline"] = "on"
        if gathering.discord_notify_gathering:
            data["discord_notify_gathering"] = "on"
        data.update(overrides)
        return data

    def test_authenticated_creator_can_select_only_gm_or_admin_fellowships(self):
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        admin_fellowship = Fellowship.objects.create(name="Admin Fellowship")
        gm_fellowship = Fellowship.objects.create(name="GM Fellowship")
        player_fellowship = Fellowship.objects.create(name="Player Fellowship")
        FellowshipMembership.objects.bulk_create(
            [
                FellowshipMembership(
                    fellowship=admin_fellowship,
                    user=user,
                    membership_type=FellowshipMembership.Type.ADMIN,
                ),
                FellowshipMembership(
                    fellowship=gm_fellowship,
                    user=user,
                    membership_type=FellowshipMembership.Type.GM,
                ),
                FellowshipMembership(
                    fellowship=player_fellowship,
                    user=user,
                    membership_type=FellowshipMembership.Type.PLAYER,
                ),
            ]
        )

        form = GatheringCreateForm(user=user)

        self.assertEqual(form.fields["fellowship"].empty_label, "No Fellowship")
        self.assertQuerySetEqual(
            form.fields["fellowship"].queryset.order_by("name"),
            [admin_fellowship, gm_fellowship],
        )

        self.client.force_login(user)
        response = self.client.get(f"{reverse('gatherings:create')}?fellowship={gm_fellowship.pk}")

        self.assertContains(response, f'<option value="{gm_fellowship.pk}" selected>')

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        ADMINS=[("Ops", "ops@example.org")],
    )
    def test_anonymous_creator_gets_public_and_admin_links(self):
        gathering_date = (timezone.localtime(timezone.now()) + timedelta(days=10)).replace(second=0, microsecond=0)

        response = self.client.post(
            reverse("gatherings:create"),
            {
                "gm_name": "Mira",
                "session_name": "Storm Keep",
                "gathering_date_day": gathering_date.strftime("%Y-%m-%d"),
                "gathering_time": gathering_date.strftime("%H:%M"),
            },
        )

        gathering = Gathering.objects.get()
        self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertIn(gathering.pk, self.client.session["claimable_gathering_ids"])
        self.assertTrue(gathering.public_hash)
        self.assertTrue(gathering.admin_hash)
        self.assertEqual(gathering.gm_name, "Mira")
        self.assertEqual(gathering.game_system, "Custom RPG")
        self.assertEqual(gathering.minimum_players, 4)
        self.assertEqual(gathering.gathering_day, gathering_date.date())
        self.assertEqual(gathering.gathering_time, gathering_date.time())
        self.assertEqual(gathering.registration_deadline, gathering.starts_at - timedelta(days=3))
        admin_response = self.client.get(reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertContains(admin_response, gathering.full_public_url(admin_response.wsgi_request))
        self.assertContains(admin_response, gathering.full_admin_url(admin_response.wsgi_request))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["ops@example.org"])
        self.assertIn("QuestBoard gathering created: Storm Keep", mail.outbox[0].subject)
        self.assertIn("A gathering was created.", mail.outbox[0].body)
        self.assertIn(gathering.full_public_url(admin_response.wsgi_request), mail.outbox[0].body)
        self.assertIn(gathering.full_admin_url(admin_response.wsgi_request), mail.outbox[0].body)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        ADMINS=[("Ops", "ops@example.org")],
        DEBUG_EMAIL=True,
        DEBUG_EMAIL_RECIPIENT="dev@example.org",
    )
    def test_admin_alerts_follow_the_debug_email_redirect(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Storm Keep",
            gathering_date=timezone.now() + timedelta(days=10),
            minimum_players=1,
        )

        NotificationService().notify_admins_gathering_created(gathering, Mock(build_absolute_uri=lambda path: path))

        self.assertEqual([message.to for message in mail.outbox], [["dev@example.org"]])

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        ADMINS=[("Ops", "ops@example.org")],
    )
    def test_admin_can_upload_gathering_image_for_pages_and_cards(self):
        media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media_root)
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        gathering = Gathering.objects.create(
            creator=user,
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
        )
        image = SimpleUploadedFile(
            "misty.gif",
            b"GIF87a\x01\x00\x01\x00\x80\x01\x00\x00\x00\x00\xff\xff\xff,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;",
            content_type="image/gif",
        )
        self.client.force_login(user)

        with self.settings(MEDIA_ROOT=media_root):
            response = self.client.post(
                reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
                self._admin_form_data(gathering, image=image),
            )

            self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
            gathering.refresh_from_db()
            self.assertTrue(gathering.image)

            admin_response = self.client.get(reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
            public_response = self.client.get(
                reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash})
            )
            self.client.force_login(user)
            profile_response = self.client.get(reverse("base:landing"))

        self.assertContains(admin_response, "multipart/form-data")
        self.assertContains(admin_response, "/media/cache/")
        self.assertContains(public_response, "/media/cache/")
        self.assertContains(profile_response, "qb-user-menu-thumbnail")
        self.assertContains(profile_response, "/media/cache/")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["ops@example.org"])
        self.assertIn("QuestBoard gathering image uploaded: Misty Vale", mail.outbox[0].subject)
        self.assertIn("A gathering image was uploaded.", mail.outbox[0].body)
        self.assertIn(gathering.image.url, mail.outbox[0].body)
        public_image_url = public_response.wsgi_request.build_absolute_uri(gathering.image.url)
        self.assertContains(public_response, f'<meta property="og:image" content="{public_image_url}">')
        self.assertContains(public_response, f'<meta name="twitter:image" content="{public_image_url}">')
        self.assertContains(public_response, '<meta property="og:image:alt" content="Image for Misty Vale.">')

    def test_public_join_page_uses_gathering_social_metadata(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
            location="Old Tower",
        )

        response = self.client.get(reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}))

        self.assertContains(response, '<meta property="og:title" content="Misty Vale">')
        self.assertContains(response, '<meta name="twitter:title" content="Misty Vale">')
        self.assertContains(response, "Misty Vale, a Dragonbane gathering by Mira")
        self.assertContains(response, "Location: Old Tower")
        self.assertNotContains(response, '<meta property="og:title" content="QuestBoard">')

    def test_anonymous_admin_cannot_upload_gathering_image(self):
        media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media_root)
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
        )
        image = SimpleUploadedFile(
            "misty.gif",
            b"GIF87a\x01\x00\x01\x00\x80\x01\x00\x00\x00\x00\xff\xff\xff,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;",
            content_type="image/gif",
        )

        with self.settings(MEDIA_ROOT=media_root):
            response = self.client.post(
                reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
                self._admin_form_data(gathering, image=image),
            )

        self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        gathering.refresh_from_db()
        self.assertFalse(gathering.image)

        admin_response = self.client.get(reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertNotContains(admin_response, 'name="image"')

    def test_admin_settings_form_uses_distinct_german_date_and_time_labels(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.make_aware(timezone.datetime(2026, 8, 15, 19, 30)),
            registration_deadline=timezone.make_aware(timezone.datetime(2026, 8, 12, 19, 30)),
            minimum_players=2,
        )

        with translation.override("de"):
            form = GatheringAdminSettingsForm(instance=gathering, user=None)

            self.assertEqual(form.fields["gathering_day"].label, "Rundendatum")
            self.assertEqual(form.fields["gathering_time"].label, "Rundenzeit (optional)")
            self.assertEqual(form.fields["registration_deadline_day"].label, "Anmeldeende")
            self.assertEqual(form.fields["registration_deadline_time"].label, "Uhrzeit (optional)")
            self.assertIn('name="gathering_day" value="2026-08-15"', str(form["gathering_day"]))
            self.assertIn('name="gathering_time" value="19:30"', str(form["gathering_time"]))
            self.assertIn('name="registration_deadline_day" value="2026-08-12"', str(form["registration_deadline_day"]))

    def test_admin_can_save_optional_gathering_information_separately(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
        )

        response = self.client.post(
            reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
            {
                "action": "save_optional_info",
                "game_system": "Forbidden Lands",
                "session_name": "Ravenland",
                "location": "South Hall",
            },
        )

        self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        gathering.refresh_from_db()
        self.assertEqual(gathering.gm_name, "Mira")
        self.assertEqual(gathering.game_system, "Forbidden Lands")
        self.assertEqual(gathering.session_name, "Ravenland")
        self.assertEqual(gathering.location, "South Hall")

    def test_admin_status_is_changed_from_modal_form_not_settings_form(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
        )

        response = self.client.get(reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))

        self.assertContains(response, "Change gathering status")
        self.assertContains(response, 'name="action" value="save_status"')
        self.assertContains(response, "Players vote on possible dates.")
        self.assertNotContains(response, '<select name="status"')

        save_response = self.client.post(
            reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
            {
                "action": "save_status",
                "status": Gathering.Status.SCHEDULING,
            },
        )

        self.assertRedirects(save_response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.SCHEDULING)

    def test_leaving_scheduling_discards_date_suggestions_and_votes(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            status=Gathering.Status.SCHEDULING,
            minimum_players=2,
        )
        suggestion = gathering.date_suggestions.create(date=timezone.localdate() + timedelta(days=10))
        participation = gathering.participations.create(nickname="Lina")
        SchedulingDateSelection.objects.create(participation=participation, suggestion=suggestion)
        admin_url = reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash})

        page_response = self.client.get(admin_url)
        self.assertContains(page_response, "Remove date poll?")
        self.assertContains(page_response, "Confirm this date on that suggestion instead.")

        response = self.client.post(admin_url, {"action": "discard_scheduling"})

        self.assertRedirects(response, admin_url)
        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.OPEN)
        self.assertEqual(gathering.date_suggestions.count(), 0)
        self.assertEqual(SchedulingDateSelection.objects.count(), 0)

    def test_leaving_scheduling_without_confirmation_redirects_without_changing_status(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            status=Gathering.Status.SCHEDULING,
            minimum_players=2,
        )
        admin_url = reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash})

        response = self.client.post(
            admin_url,
            {"action": "save_status", "status": Gathering.Status.CANCELLED},
        )

        self.assertRedirects(response, admin_url)
        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.SCHEDULING)

    def test_confirming_open_gathering_without_date_redirects_with_error(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            minimum_players=2,
        )
        admin_url = reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash})

        response = self.client.post(
            admin_url,
            {"action": "save_status", "status": Gathering.Status.CONFIRMED},
            follow=True,
        )

        self.assertRedirects(response, admin_url)
        self.assertContains(response, "A gathering date is required before selecting this status.")
        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.OPEN)

    def test_admin_can_delete_gathering_after_confirmation(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            minimum_players=2,
        )
        session = self.client.session
        session["claimable_gathering_ids"] = [gathering.pk]
        session.save()
        admin_url = reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash})

        page_response = self.client.get(admin_url)
        self.assertContains(page_response, 'name="confirmation" value="delete"')

        unconfirmed_response = self.client.post(admin_url, {"action": "delete"})
        self.assertRedirects(unconfirmed_response, admin_url)
        self.assertTrue(Gathering.objects.filter(pk=gathering.pk).exists())

        response = self.client.post(admin_url, {"action": "delete", "confirmation": "delete"})
        self.assertRedirects(response, reverse("base:landing"))
        self.assertFalse(Gathering.objects.filter(pk=gathering.pk).exists())
        self.assertNotIn(gathering.pk, self.client.session.get("claimable_gathering_ids", []))

    def test_fixed_date_gathering_can_be_downloaded_as_ical(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_day=timezone.localdate() + timedelta(days=10),
            gathering_time=time(18, 0),
            location="South Hall",
            minimum_players=2,
        )

        response = self.client.get(reverse("gatherings:calendar", kwargs={"public_hash": gathering.public_hash}))

        self.assertEqual(response["Content-Type"], "text/calendar; charset=utf-8")
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="misty-vale.ics"')
        self.assertContains(response, "BEGIN:VCALENDAR")
        self.assertContains(response, gathering.session_name)
        self.assertContains(response, "LOCATION:South Hall")
        self.assertContains(response, "DESCRIPTION:Dragonbane with Mira - http://testserver")
        self.assertNotContains(response, r"\\n")

    def test_authenticated_creator_uses_profile_name(self):
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
            name="Mira Stone",
        )
        gathering_date = (timezone.localtime(timezone.now()) + timedelta(days=10)).replace(second=0, microsecond=0)
        self.client.force_login(user)

        response = self.client.post(
            reverse("gatherings:create"),
            {
                "session_name": "Storm Keep",
                "gathering_date_day": gathering_date.strftime("%Y-%m-%d"),
                "gathering_time": gathering_date.strftime("%H:%M"),
            },
        )

        gathering = Gathering.objects.get()
        self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertEqual(gathering.creator, user)
        self.assertEqual(gathering.gm_name, "Mira Stone")
        self.assertNotIn("claimable_gathering_ids", self.client.session)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        ADMINS=[("Ops", "ops@example.org")],
    )
    def test_anonymous_creator_can_create_scheduling_poll(self):
        first_date = timezone.localdate() + timedelta(days=10)
        second_date = timezone.localdate() + timedelta(days=11)

        page_response = self.client.get(reverse("gatherings:schedule_create"))
        self.assertEqual(page_response.context["form"]["gm_name"].value(), "")

        response = self.client.post(
            reverse("gatherings:schedule_create"),
            {
                "gm_name": "Mira",
                "session_name": "Storm Keep",
                "suggestions-TOTAL_FORMS": "2",
                "suggestions-INITIAL_FORMS": "0",
                "suggestions-MIN_NUM_FORMS": "1",
                "suggestions-MAX_NUM_FORMS": "1000",
                "suggestions-0-date": first_date.strftime("%Y-%m-%d"),
                "suggestions-0-time": "18:30",
                "suggestions-1-date": second_date.strftime("%Y-%m-%d"),
                "suggestions-1-time": "",
            },
        )

        gathering = Gathering.objects.get()
        self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertEqual(gathering.status, Gathering.Status.SCHEDULING)
        self.assertIsNone(gathering.gathering_day)
        self.assertIsNone(gathering.registration_deadline)
        self.assertEqual(gathering.date_suggestions.count(), 2)
        self.assertIn(gathering.pk, self.client.session["claimable_gathering_ids"])
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["ops@example.org"])
        self.assertIn("QuestBoard gathering created: Storm Keep", mail.outbox[0].subject)
        self.assertIn("When: Date poll", mail.outbox[0].body)

    def test_scheduling_participant_selects_available_dates(self):
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            status=Gathering.Status.SCHEDULING,
            minimum_players=2,
        )
        first = gathering.date_suggestions.create(date=timezone.localdate() + timedelta(days=10))
        second = gathering.date_suggestions.create(
            date=timezone.localdate() + timedelta(days=11),
            time=time(19, 0),
        )

        response = self.client.post(
            reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}),
            {
                "nickname": "Mira",
                "date_suggestions": [str(first.pk), str(second.pk)],
            },
        )

        self.assertRedirects(response, reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}))
        participation = gathering.participations.get()
        self.assertEqual(participation.date_selections.count(), 2)
        self.assertEqual(
            set(SchedulingDateSelection.objects.values_list("suggestion_id", flat=True)),
            {first.pk, second.pk},
        )

    def test_scheduling_join_form_shows_weekdays_and_select_all(self):
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            status=Gathering.Status.SCHEDULING,
            minimum_players=2,
        )
        suggestion = gathering.date_suggestions.create(
            date=timezone.datetime(2026, 6, 27).date(),
            time=time(19, 0),
        )

        response = self.client.get(reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}))

        self.assertContains(response, "Select all dates")
        self.assertContains(response, "data-select-all-date-suggestions")
        self.assertContains(response, "Saturday")
        self.assertContains(response, str(suggestion.date.year))

    def test_public_gathering_shows_edit_link_only_to_authenticated_creator(self):
        creator = get_user_model().objects.create_user(
            username="mira", email="mira@example.com", password="secret-pass"
        )
        gathering = Gathering.objects.create(
            creator=creator,
            game_system="Dragonbane",
            session_name="Misty Vale",
            minimum_players=2,
        )
        public_url = reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash})

        anonymous_response = self.client.get(public_url)
        self.assertNotContains(anonymous_response, "Edit gathering")
        self.assertNotContains(anonymous_response, gathering.admin_url())

        self.client.force_login(creator)
        creator_response = self.client.get(public_url)
        self.assertContains(creator_response, "Edit gathering")
        self.assertContains(creator_response, gathering.admin_url())

        other_user = get_user_model().objects.create_user(
            username="ash", email="ash@example.com", password="secret-pass"
        )
        self.client.force_login(other_user)
        other_response = self.client.get(public_url)
        self.assertNotContains(other_response, "Edit gathering")
        self.assertNotContains(other_response, gathering.admin_url())

    def test_scheduling_participant_can_change_date_selection(self):
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            status=Gathering.Status.SCHEDULING,
            minimum_players=2,
        )
        first = gathering.date_suggestions.create(date=timezone.localdate() + timedelta(days=10))
        second = gathering.date_suggestions.create(date=timezone.localdate() + timedelta(days=11))
        session = self.client.session
        session["participant"] = "Mira"
        session.save()
        participation = gathering.participations.create(nickname="Mira", session_key=session.session_key)
        SchedulingDateSelection.objects.create(participation=participation, suggestion=first)

        response = self.client.get(reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}))

        options = [choice.data for choice in response.context["selection_form"]["date_suggestions"]]
        self.assertEqual(
            [(option["suggestion"], option["selected"], option["vote_count"]) for option in options],
            [(first, True, 1), (second, False, 0)],
        )

        response = self.client.post(
            reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}),
            {"action": "update_dates", "date_suggestions": [str(second.pk)]},
        )

        self.assertRedirects(response, reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}))
        self.assertEqual(
            set(participation.date_selections.values_list("suggestion_id", flat=True)),
            {second.pk},
        )

    def test_scheduling_participant_must_select_at_least_one_date(self):
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            status=Gathering.Status.SCHEDULING,
            minimum_players=2,
        )
        gathering.date_suggestions.create(date=timezone.localdate() + timedelta(days=10))

        response = self.client.post(
            reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}),
            {"nickname": "Mira"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Select at least one date.")
        self.assertEqual(gathering.participations.count(), 0)

    def test_admin_confirms_scheduling_poll_from_suggestion(self):
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            status=Gathering.Status.SCHEDULING,
            minimum_players=2,
        )
        suggestion = gathering.date_suggestions.create(
            date=timezone.localdate() + timedelta(days=10),
            time=time(19, 0),
        )
        other_suggestion = gathering.date_suggestions.create(date=timezone.localdate() + timedelta(days=11))
        attending = gathering.participations.create(nickname="Ash")
        attending.date_selections.create(suggestion=suggestion)
        elsewhere = gathering.participations.create(nickname="Vale")
        elsewhere.date_selections.create(suggestion=other_suggestion)
        gathering.participations.create(nickname="Undecided")
        self.assertEqual(
            self.client.get(reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash})).context[
                "poll_voter_count"
            ],
            2,
        )

        response = self.client.post(
            reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
            {"action": "confirm_suggestion", "suggestion_id": suggestion.pk},
        )

        self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.CONFIRMED)
        self.assertEqual(gathering.gathering_day, suggestion.date)
        self.assertEqual(gathering.gathering_time, suggestion.time)
        self.assertTrue(gathering.notification_events.filter(event=NotificationEvent.Event.CONFIRMED).exists())
        # Only those who can make the picked date stay in the party.
        self.assertEqual(list(gathering.participations.all()), [attending])

        # A second manager confirming another date at the same time still holds the poll as it was
        # loaded (scheduling); the claim on the status stops them, so they cannot prune the party.
        stale = Gathering.objects.get(pk=gathering.pk)
        stale.status = Gathering.Status.SCHEDULING
        with patch.object(GatheringAdminView, "get_object", return_value=stale):
            self.client.post(
                reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
                {"action": "confirm_suggestion", "suggestion_id": other_suggestion.pk},
            )
        gathering.refresh_from_db()
        self.assertEqual(gathering.gathering_day, suggestion.date)
        self.assertEqual(list(gathering.participations.all()), [attending])

    def test_gathering_pages_link_to_attached_fellowship(self):
        fellowship = Fellowship.objects.create(name="Lantern Company")
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            fellowship=fellowship,
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
        )

        public_response = self.client.get(gathering.public_url())

        self.assertContains(public_response, fellowship.get_absolute_url())

    def test_admin_removes_scheduling_date_suggestion(self):
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            status=Gathering.Status.SCHEDULING,
            minimum_players=2,
        )
        suggestion = gathering.date_suggestions.create(date=timezone.localdate() + timedelta(days=10))
        # The admin link page has no Manage tab: it removes dates in its poll panel.
        page = self.client.get(reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertContains(page, f'type="submit" form="remove-suggestion-{suggestion.pk}"')
        self.assertContains(page, f'id="remove-suggestion-{suggestion.pk}"')
        self.assertNotContains(page, 'href="#poll-dates"')

        response = self.client.post(
            reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
            {"action": "remove_suggestion", "suggestion_id": suggestion.pk},
        )

        self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertFalse(gathering.date_suggestions.filter(pk=suggestion.pk).exists())

    @patch("gatherings.services.requests.post")
    def test_admin_confirms_scheduling_poll_with_discord_enabled(self, post):
        post.return_value = Mock()
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            status=Gathering.Status.SCHEDULING,
            minimum_players=2,
            discord_webhook="https://discord.com/api/webhooks/123/abc",
            post_to_discord=True,
        )
        suggestion = gathering.date_suggestions.create(
            date=timezone.localdate() + timedelta(days=10),
            time=time(19, 0),
        )

        response = self.client.post(
            reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
            {"action": "confirm_suggestion", "suggestion_id": suggestion.pk},
        )

        self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.CONFIRMED)
        self.assertEqual(post.call_count, 1)
        embed = post.call_args.kwargs["json"]["embeds"][0]
        self.assertEqual(embed["title"], "Gathering confirmed")

    def test_admin_can_add_dates_after_switching_open_gathering_to_scheduling(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
        )
        suggestion_date = timezone.localdate() + timedelta(days=12)

        switch_response = self.client.post(
            reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
            {
                "action": "save_status",
                "status": Gathering.Status.SCHEDULING,
            },
        )

        self.assertRedirects(switch_response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.SCHEDULING)

        admin_response = self.client.get(reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertContains(admin_response, "No date suggestions have been added yet.")
        self.assertContains(admin_response, 'name="action" value="add_date_suggestions"')

        add_response = self.client.post(
            reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
            {
                "action": "add_date_suggestions",
                "admin_suggestions-TOTAL_FORMS": "3",
                "admin_suggestions-INITIAL_FORMS": "0",
                "admin_suggestions-MIN_NUM_FORMS": "1",
                "admin_suggestions-MAX_NUM_FORMS": "1000",
                "admin_suggestions-0-date": suggestion_date.strftime("%Y-%m-%d"),
                "admin_suggestions-0-time": "19:30",
                "admin_suggestions-1-date": "",
                "admin_suggestions-1-time": "",
                "admin_suggestions-2-date": "",
                "admin_suggestions-2-time": "",
            },
        )

        self.assertRedirects(add_response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertEqual(gathering.date_suggestions.count(), 1)
        suggestion = gathering.date_suggestions.get()
        self.assertEqual(suggestion.date, suggestion_date)
        self.assertEqual(suggestion.time, time(19, 30))

    def test_anonymous_participant_requires_email_for_notifications(self):
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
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

    def test_participant_cannot_join_when_maximum_players_reached(self):
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=1,
            maximum_players=1,
        )
        gathering.participations.create(nickname="Mira")

        response = self.client.post(
            reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}),
            {"nickname": "Ash"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "The maximum number of players has already joined.")
        self.assertEqual(gathering.participations.count(), 1)

    def test_existing_session_participant_can_leave_instead_of_joining_again(self):
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=1,
            maximum_players=2,
        )

        join_response = self.client.post(
            reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}),
            {"nickname": "Mira"},
        )

        self.assertRedirects(
            join_response, reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash})
        )
        participation = gathering.participations.get()
        self.assertEqual(participation.session_key, self.client.session.session_key)

        response = self.client.get(reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}))

        self.assertContains(response, "You joined this gathering as Mira.")
        self.assertContains(response, "Leave gathering")
        self.assertNotContains(response, "Join gathering")

        remove_response = self.client.post(
            reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}),
            {"action": "remove"},
        )

        self.assertRedirects(
            remove_response, reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash})
        )
        self.assertEqual(gathering.participations.count(), 0)

    def test_existing_user_participant_can_leave_instead_of_joining_again(self):
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=1,
        )
        gathering.participations.create(nickname="Mira", user=user)
        self.client.force_login(user)

        response = self.client.get(reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}))

        self.assertContains(response, "You joined this gathering as Mira.")
        self.assertContains(response, "Leave gathering")
        self.assertNotContains(response, "Join gathering")

    def test_authenticated_user_gets_profile_name_as_default_participation_name(self):
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
            name="Mira Stone",
        )
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=1,
        )
        self.client.force_login(user)

        response = self.client.get(reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}))

        self.assertContains(response, 'name="nickname"')
        self.assertContains(response, 'value="Mira Stone"')

    def test_authenticated_participation_is_linked_to_user(self):
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=1,
        )
        self.client.force_login(user)

        response = self.client.post(
            reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}),
            {"nickname": "Mira"},
        )

        self.assertRedirects(response, gathering.public_url())
        self.assertEqual(gathering.participations.get().user, user)

    def test_deadline_task_confirms_when_minimum_is_met(self):
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=5),
            registration_deadline=timezone.now() - timedelta(minutes=1),
            minimum_players=1,
        )
        gathering.participations.create(nickname="Ash")

        process_registration_deadlines()

        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.CONFIRMED)

    def test_deadline_task_ignores_scheduling_polls(self):
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            status=Gathering.Status.SCHEDULING,
            registration_deadline=timezone.now() - timedelta(minutes=1),
            minimum_players=1,
        )
        gathering.participations.create(nickname="Ash")

        process_registration_deadlines()

        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.SCHEDULING)

    @patch("gatherings.tasks.notification_service.notify")
    def test_gathering_reminder_task_sends_once(self, notify):
        starts_at = timezone.localtime(timezone.now() + timedelta(days=1)).replace(second=0, microsecond=0)
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=starts_at,
            registration_deadline=timezone.now() - timedelta(days=1),
            minimum_players=1,
            status=Gathering.Status.CONFIRMED,
        )
        gathering.participations.create(
            nickname="Ash",
            email="ash@example.com",
            notifications_enabled=True,
        )

        send_due_reminders()
        send_due_reminders()

        self.assertEqual(notify.call_count, 1)
        notify.assert_called_once_with(gathering, NotificationEvent.Event.GATHERING_REMINDER)
        gathering.refresh_from_db()
        self.assertIsNotNone(gathering.gathering_reminder_sent_at)

    @patch("gatherings.tasks.notification_service.notify")
    def test_gathering_reminder_task_marks_sent_before_notifying(self, notify):
        starts_at = timezone.localtime(timezone.now() + timedelta(days=1)).replace(second=0, microsecond=0)
        Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=starts_at,
            registration_deadline=timezone.now() - timedelta(days=1),
            minimum_players=1,
            status=Gathering.Status.CONFIRMED,
        )

        def assert_marked_sent(gathering, event):
            gathering.refresh_from_db()
            self.assertEqual(event, NotificationEvent.Event.GATHERING_REMINDER)
            self.assertIsNotNone(gathering.gathering_reminder_sent_at)

        notify.side_effect = assert_marked_sent

        send_due_reminders()

        notify.assert_called_once()

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_gathering_reminder_task_does_not_resend_existing_reminder_event(self):
        starts_at = timezone.localtime(timezone.now() + timedelta(days=1)).replace(second=0, microsecond=0)
        gathering = Gathering.objects.create(
            game_system="Tirakans Reiche",
            session_name="Die Ewigkeit des Todes",
            gathering_date=starts_at,
            registration_deadline=timezone.now() - timedelta(days=1),
            minimum_players=1,
            status=Gathering.Status.CONFIRMED,
        )
        gathering.participations.create(
            nickname="Ela",
            email="ela@example.com",
            notifications_enabled=True,
        )
        NotificationEvent.objects.create(
            gathering=gathering,
            event=NotificationEvent.Event.GATHERING_REMINDER,
        )

        send_due_reminders()

        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(
            gathering.notification_events.filter(event=NotificationEvent.Event.GATHERING_REMINDER).count(),
            1,
        )
        gathering.refresh_from_db()
        self.assertIsNotNone(gathering.gathering_reminder_sent_at)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        SITE_URL="https://questboard.example",
    )
    def test_one_shot_notifications_are_not_emailed_twice(self):
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=5),
            registration_deadline=timezone.now() - timedelta(days=1),
            minimum_players=1,
            status=Gathering.Status.CONFIRMED,
        )
        gathering.participations.create(
            nickname="Ash",
            email="ash@example.com",
            notifications_enabled=True,
        )

        first_sent = NotificationService().notify(gathering, NotificationEvent.Event.CONFIRMED)
        second_sent = NotificationService().notify(gathering, NotificationEvent.Event.CONFIRMED)

        self.assertTrue(first_sent)
        self.assertFalse(second_sent)
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertEqual(email.subject, "QuestBoard: Gathering confirmed - Cold Orbit")
        self.assertIn("Cold Orbit has been confirmed.", email.body)
        self.assertEqual(email.alternatives[0].mimetype, "text/html")
        self.assertIn("This gathering has been confirmed.", email.alternatives[0].content)
        self.assertIn(
            f"https://questboard.example{gathering.public_url()}",
            email.alternatives[0].content,
        )
        self.assertEqual(
            gathering.notification_events.filter(event=NotificationEvent.Event.CONFIRMED).count(),
            1,
        )

    def _only_attachment(self, email):
        self.assertEqual(len(email.attachments), 1)
        return email.attachments[0]

    def _unfolded_ical(self, attachment):
        return attachment.get_payload(decode=True).decode("utf-8").replace("\r\n ", "")

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        SITE_URL="https://questboard.example",
        DEFAULT_FROM_EMAIL="QuestBoard <quests@questboard.example>",
    )
    def test_confirmed_notification_includes_calendar_invite(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=5),
            location="South Hall",
            registration_deadline=timezone.now() - timedelta(days=1),
            minimum_players=1,
            status=Gathering.Status.CONFIRMED,
        )
        gathering.participations.create(
            nickname="Ash",
            email="ash@example.com",
            notifications_enabled=True,
        )

        NotificationService().notify(gathering, NotificationEvent.Event.CONFIRMED)

        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertEqual(email.extra_headers["Content-class"], "urn:content-classes:calendarmessage")
        invite = self._only_attachment(email)
        self.assertEqual(invite.get_content_type(), "text/calendar")
        self.assertEqual(invite.get_param("method"), "REQUEST")
        self.assertEqual(invite.get_filename(), "cold-orbit.ics")
        ical = self._unfolded_ical(invite)
        self.assertIn("METHOD:REQUEST", ical)
        self.assertIn("STATUS:CONFIRMED", ical)
        self.assertIn("SEQUENCE:0", ical)
        self.assertIn(f"UID:gathering-{gathering.pk}@questboard", ical)
        self.assertIn("DTSTART:", ical)
        self.assertIn("DTEND:", ical)
        self.assertIn("SUMMARY:Cold Orbit", ical)
        self.assertIn("LOCATION:South Hall", ical)
        self.assertIn('ORGANIZER;CN="Mira":mailto:quests@questboard.example', ical)
        self.assertIn('ATTENDEE;CN="Ash";PARTSTAT=ACCEPTED;RSVP=FALSE:mailto:ash@example.com', ical)
        self.assertIn(f"https://questboard.example{gathering.public_url()}", ical)
        self.assertIn("calendar invitation is attached", email.body)
        self.assertIn("calendar invitation is attached", email.alternatives[0].content)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_cancelled_notification_includes_calendar_cancellation(self):
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=5),
            registration_deadline=timezone.now() - timedelta(minutes=1),
            minimum_players=2,
        )
        gathering.participations.create(
            nickname="Ash",
            email="ash@example.com",
            notifications_enabled=True,
        )

        process_registration_deadlines()

        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.CANCELLED)
        self.assertEqual(len(mail.outbox), 1)
        invite = self._only_attachment(mail.outbox[0])
        self.assertEqual(invite.get_content_type(), "text/calendar")
        self.assertEqual(invite.get_param("method"), "CANCEL")
        ical = self._unfolded_ical(invite)
        self.assertIn("METHOD:CANCEL", ical)
        self.assertIn("STATUS:CANCELLED", ical)
        self.assertIn("SEQUENCE:1", ical)
        self.assertIn(f"UID:gathering-{gathering.pk}@questboard", ical)
        self.assertIn("calendar cancellation is attached", mail.outbox[0].body)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_gathering_reminder_includes_calendar_invite(self):
        starts_at = timezone.localtime(timezone.now() + timedelta(days=1)).replace(second=0, microsecond=0)
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=starts_at,
            registration_deadline=timezone.now() - timedelta(days=1),
            minimum_players=1,
            status=Gathering.Status.CONFIRMED,
        )
        gathering.participations.create(
            nickname="Ash",
            email="ash@example.com",
            notifications_enabled=True,
        )

        send_due_reminders()

        self.assertEqual(len(mail.outbox), 1)
        invite = self._only_attachment(mail.outbox[0])
        self.assertEqual(invite.get_content_type(), "text/calendar")
        self.assertEqual(invite.get_param("method"), "REQUEST")
        self.assertIn("STATUS:CONFIRMED", self._unfolded_ical(invite))

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_deadline_approaching_notification_has_no_calendar_attachment(self):
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=5),
            registration_deadline=timezone.now() + timedelta(hours=12),
            minimum_players=1,
        )
        gathering.participations.create(
            nickname="Ash",
            email="ash@example.com",
            notifications_enabled=True,
        )

        send_due_reminders()

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].attachments, [])
        self.assertNotIn("Content-class", mail.outbox[0].extra_headers)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_participant_joined_notification_has_no_calendar_attachment(self):
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=5),
            minimum_players=1,
        )
        gathering.participations.create(
            nickname="Ash",
            email="ash@example.com",
            notifications_enabled=True,
        )

        NotificationService().notify(gathering, NotificationEvent.Event.PARTICIPANT_JOINED)

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].attachments, [])
        self.assertNotIn("Content-class", mail.outbox[0].extra_headers)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_notifications_are_sent_individually_to_each_participant(self):
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=5),
            minimum_players=1,
            status=Gathering.Status.CONFIRMED,
        )
        gathering.participations.create(
            nickname="Ash",
            email="ash@example.com",
            notifications_enabled=True,
        )
        gathering.participations.create(
            nickname="Bo",
            email="bo@example.com",
            notifications_enabled=True,
        )
        gathering.participations.create(nickname="Silent")

        NotificationService().notify(gathering, NotificationEvent.Event.CONFIRMED)

        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            {email.to[0] for email in mail.outbox},
            {"ash@example.com", "bo@example.com"},
        )
        for email in mail.outbox:
            self.assertEqual(len(email.to), 1)
            ical = self._unfolded_ical(self._only_attachment(email))
            self.assertIn(f"mailto:{email.to[0]}", ical)
            other = ({"ash@example.com", "bo@example.com"} - {email.to[0]}).pop()
            self.assertNotIn(other, ical)

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_manual_status_change_to_confirmed_includes_calendar_invite(self):
        fellowship = Fellowship.objects.create(name="Lantern Company")
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=5),
            registration_deadline=timezone.now() + timedelta(days=2),
            minimum_players=1,
            fellowship=fellowship,
        )
        gathering.participations.create(
            nickname="Ash",
            email="ash@example.com",
            notifications_enabled=True,
        )

        gm = get_user_model().objects.create_user(username="mira", password="pw")
        FellowshipMembership.objects.create(
            fellowship=fellowship, user=gm, membership_type=FellowshipMembership.Type.GM
        )
        self.client.force_login(gm)

        response = self.client.post(
            gathering.public_url(), {"action": "save_status", "status": Gathering.Status.CONFIRMED}
        )

        self.assertRedirects(response, gathering.public_url())
        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.CONFIRMED)
        self.assertEqual(
            gathering.notification_events.filter(event=NotificationEvent.Event.CONFIRMED).count(),
            1,
        )
        self.assertEqual(
            FellowshipActivity.objects.filter(
                fellowship=fellowship,
                event=FellowshipActivity.Event.GATHERING_CONFIRMED,
            ).count(),
            1,
        )
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertEqual(email.to, ["ash@example.com"])
        invite = self._only_attachment(email)
        self.assertEqual(invite.get_param("method"), "REQUEST")
        self.assertIn("STATUS:CONFIRMED", self._unfolded_ical(invite))

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_manual_status_change_to_cancelled_includes_calendar_cancellation(self):
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=5),
            registration_deadline=timezone.now() + timedelta(days=2),
            minimum_players=1,
            status=Gathering.Status.CONFIRMED,
        )
        gathering.participations.create(
            nickname="Ash",
            email="ash@example.com",
            notifications_enabled=True,
        )

        response = self.client.post(
            reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
            {"action": "save_status", "status": Gathering.Status.CANCELLED},
        )

        self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        gathering.refresh_from_db()
        self.assertEqual(gathering.status, Gathering.Status.CANCELLED)
        self.assertTrue(gathering.notification_events.filter(event=NotificationEvent.Event.CANCELLED).exists())
        self.assertEqual(len(mail.outbox), 1)
        invite = self._only_attachment(mail.outbox[0])
        self.assertEqual(invite.get_param("method"), "CANCEL")
        self.assertIn("STATUS:CANCELLED", self._unfolded_ical(invite))

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_manual_reconfirmation_does_not_resend_calendar_invite(self):
        gathering = Gathering.objects.create(
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_date=timezone.now() + timedelta(days=5),
            registration_deadline=timezone.now() + timedelta(days=2),
            minimum_players=1,
        )
        gathering.participations.create(
            nickname="Ash",
            email="ash@example.com",
            notifications_enabled=True,
        )
        admin_url = reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash})

        for status in (Gathering.Status.CONFIRMED, Gathering.Status.OPEN, Gathering.Status.CONFIRMED):
            self.client.post(admin_url, {"action": "save_status", "status": status})

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            gathering.notification_events.filter(event=NotificationEvent.Event.CONFIRMED).count(),
            1,
        )

    @override_settings(SITE_URL="https://questboard.example")
    @patch("gatherings.services.requests.post")
    def test_discord_payload_uses_gathering_sender_and_favicon(self, post):
        post.return_value = Mock()
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
            discord_webhook="https://discord.com/api/webhooks/123/abc",
            post_to_discord=True,
        )

        NotificationService()._post_discord(gathering.discord_webhook, "A message", gathering=gathering)

        post.assert_called_once_with(
            gathering.discord_webhook,
            json={
                "content": "A message",
                "username": "QuestBoard - Misty Vale",
                "avatar_url": "https://questboard.example/static/img/favicon.png",
            },
            timeout=5,
            allow_redirects=False,
        )

    @patch("gatherings.services.requests.post")
    def test_discord_payload_uses_request_for_favicon_url(self, post):
        post.return_value = Mock()
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
            discord_webhook="https://discord.com/api/webhooks/123/abc",
            post_to_discord=True,
        )
        request = self.client.get(
            reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash})
        ).wsgi_request

        NotificationService()._post_discord(
            gathering.discord_webhook,
            "A message",
            gathering=gathering,
            request=request,
        )

        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["username"], "QuestBoard - Misty Vale")
        self.assertEqual(payload["avatar_url"], "http://testserver/static/img/favicon.png")

    @override_settings(SITE_URL="https://questboard.example")
    @patch("gatherings.services.requests.post")
    def test_discord_notification_uses_embed_box(self, post):
        post.return_value = Mock()
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
            discord_webhook="https://discord.com/api/webhooks/123/abc",
            post_to_discord=True,
        )
        participation = gathering.participations.create(nickname="Mira")

        NotificationService().notify(
            gathering,
            NotificationEvent.Event.PARTICIPANT_JOINED,
            participation=participation,
        )

        payload = post.call_args.kwargs["json"]
        self.assertNotIn("content", payload)
        self.assertEqual(payload["username"], "QuestBoard - Misty Vale")
        self.assertEqual(payload["avatar_url"], "https://questboard.example/static/img/favicon.png")
        self.assertEqual(len(payload["embeds"]), 1)
        embed = payload["embeds"][0]
        self.assertEqual(embed["title"], "Participant joined")
        self.assertEqual(embed["color"], 0xC99B3F)
        self.assertEqual(embed["thumbnail"]["url"], "https://questboard.example/static/img/favicon.png")
        self.assertEqual(embed["footer"]["icon_url"], "https://questboard.example/static/img/favicon.png")
        self.assertIn("Mira joined Misty Vale", embed["description"])
        self.assertIn("https://questboard.example/gatherings/", embed["url"])
        field_names = {field["name"] for field in embed["fields"]}
        self.assertIn("Session", field_names)
        self.assertIn("Join the gathering", field_names)

    @override_settings(SITE_URL="https://questboard.example")
    @patch("gatherings.services.requests.post")
    def test_discord_notification_settings_gate_events(self, post):
        post.return_value = Mock()
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
            discord_webhook="https://discord.com/api/webhooks/123/abc",
            post_to_discord=True,
            discord_notify_participant_joined=False,
            discord_notify_participant_left=True,
        )
        participation = gathering.participations.create(nickname="Mira")

        NotificationService().notify(
            gathering,
            NotificationEvent.Event.PARTICIPANT_JOINED,
            participation=participation,
        )
        self.assertFalse(post.called)

        NotificationService().notify(
            gathering,
            NotificationEvent.Event.PARTICIPANT_LEFT,
            participation=participation,
        )
        self.assertEqual(post.call_count, 1)
        embed = post.call_args.kwargs["json"]["embeds"][0]
        self.assertEqual(embed["title"], "Participant left")

    @patch("gatherings.services.requests.post")
    def test_admin_can_manually_announce_gathering_on_discord(self, post):
        post.return_value = Mock()
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
            discord_webhook="https://discord.com/api/webhooks/123/abc",
            post_to_discord=True,
        )

        response = self.client.post(
            reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
            self._admin_form_data(gathering, action="announce_discord"),
        )

        self.assertRedirects(response, reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))
        self.assertEqual(post.call_count, 1)
        embed = post.call_args.kwargs["json"]["embeds"][0]
        self.assertEqual(embed["title"], "New QuestBoard gathering")

    @override_settings(SITE_URL="https://questboard.example")
    @patch("gatherings.services.requests.post")
    def test_discord_embed_includes_gathering_image(self, post):
        post.return_value = Mock()
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
            discord_webhook="https://discord.com/api/webhooks/123/abc",
            post_to_discord=True,
            image="gatherings/misty.gif",
        )
        participation = gathering.participations.create(nickname="Mira")

        NotificationService().notify(
            gathering,
            NotificationEvent.Event.PARTICIPANT_JOINED,
            participation=participation,
        )

        embed = post.call_args.kwargs["json"]["embeds"][0]
        self.assertEqual(embed["image"]["url"], "https://questboard.example/media/gatherings/misty.gif")

    def test_admin_page_splits_discord_notifications_from_gathering_settings(self):
        gathering = Gathering.objects.create(
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
        )

        response = self.client.get(reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}))

        self.assertContains(response, "Discord Notifications")
        self.assertContains(response, "Announce gathering on Discord")
        self.assertContains(response, "Create a Discord webhook")

    def test_invalid_discord_settings_do_not_bind_gathering_settings_form(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
            discord_webhook="https://discord.com/api/webhooks/123/abc",
            post_to_discord=True,
        )

        response = self.client.post(
            reverse("gatherings:admin", kwargs={"admin_hash": gathering.admin_hash}),
            {
                "action": "save_discord_settings",
                "post_to_discord": "on",
                "discord_webhook": "",
                "discord_notify_participant_joined": "on",
                "discord_notify_deadline": "on",
                "discord_notify_gathering": "on",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["settings_form"].is_bound)
        self.assertContains(response, "A Discord webhook URL is required when Discord notifications are enabled.")
        self.assertNotContains(response, "This field is required.")


class DiscordWebhookValidationTests(TestCase):
    """The webhook is attacker-controllable, so it must not address arbitrary hosts."""

    def test_accepts_official_discord_hosts(self):
        for url in (
            "https://discord.com/api/webhooks/123/abc",
            "https://discordapp.com/api/webhooks/123/abc",
            "https://canary.discord.com/api/webhooks/123/abc",
            "https://ptb.discord.com/api/webhooks/123/abc",
        ):
            with self.subTest(url=url):
                validate_discord_webhook(url)

    def test_blank_webhook_is_allowed(self):
        validate_discord_webhook("")

    def test_rejects_internal_and_spoofed_targets(self):
        for url in (
            "http://169.254.169.254/latest/meta-data/",
            "https://localhost:6379/",
            "https://10.0.0.5/webhook",
            "http://discord.com/api/webhooks/123/abc",
            "https://discord.com.evil.example/webhook",
            "https://evil.example/discord.com/webhook",
            "https://discord.com@evil.example/webhook",
            "https://discord.com:8443/api/webhooks/123/abc",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ValidationError):
                    validate_discord_webhook(url)

    def test_admin_form_rejects_an_internal_webhook(self):
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_day=timezone.localdate() + timedelta(days=7),
            minimum_players=2,
        )
        form = GatheringAdminDiscordForm(
            {"discord_webhook": "http://169.254.169.254/", "post_to_discord": True},
            instance=gathering,
        )

        self.assertFalse(form.is_valid())
        self.assertIn("discord_webhook", form.errors)

    @patch("gatherings.services.requests.post")
    def test_service_refuses_a_stored_non_discord_webhook(self, mock_post):
        """Rows predating the validator must not be posted to either."""
        gathering = Gathering.objects.create(
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_day=timezone.localdate() + timedelta(days=7),
            minimum_players=2,
            post_to_discord=True,
            discord_webhook="http://169.254.169.254/latest/meta-data/",
        )

        NotificationService()._post_discord(gathering.discord_webhook, content="hi", gathering=gathering)

        mock_post.assert_not_called()

    @patch("gatherings.services.requests.post")
    def test_service_does_not_follow_redirects(self, mock_post):
        NotificationService()._post_discord("https://discord.com/api/webhooks/123/abc", content="hi")

        mock_post.assert_called_once()
        self.assertFalse(mock_post.call_args.kwargs["allow_redirects"])

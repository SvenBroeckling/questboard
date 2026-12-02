import shutil
import tempfile
from datetime import date, timedelta
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from gatherings.models import Gathering, Participation
from gatherings.services import notification_service

from ..models import (
    Fellowship,
    FellowshipAccessRequest,
    FellowshipActivity,
    FellowshipAvailability,
    FellowshipInvitation,
    FellowshipMembership,
)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class FellowshipWorkflowTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.admin = user_model.objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        self.member = user_model.objects.create_user(
            username="ash",
            email="ash@example.com",
            password="secret-pass",
        )
        self.other_user = user_model.objects.create_user(
            username="vale",
            email="vale@example.com",
            password="secret-pass",
        )
        self.fellowship = Fellowship.create_for_user(
            user=self.admin,
            name="Lantern Company",
            description="Regular explorers",
        )

    def test_creation_adds_admin_and_activity(self):
        self.assertTrue(
            FellowshipMembership.objects.filter(
                fellowship=self.fellowship,
                user=self.admin,
                membership_type=FellowshipMembership.Type.ADMIN,
            ).exists()
        )

    def test_slug_is_unique_and_immutable_after_creation(self):
        duplicate = Fellowship.create_for_user(user=self.member, name=self.fellowship.name)

        self.assertEqual(self.fellowship.slug, "lantern-company")
        self.assertEqual(duplicate.slug, "lantern-company-2")

        self.fellowship.name = "Renamed Company"
        self.fellowship.save()
        self.fellowship.refresh_from_db()
        self.assertEqual(self.fellowship.slug, "lantern-company")

        self.fellowship.slug = "renamed-company"
        with self.assertRaises(ValidationError):
            self.fellowship.save()

    def test_detail_url_uses_slug(self):
        self.fellowship.is_public = True
        self.fellowship.save(update_fields=["is_public"])

        self.assertEqual(self.fellowship.get_absolute_url(), "/fellowships/lantern-company/")
        self.assertEqual(self.client.get(self.fellowship.get_absolute_url()).status_code, 200)
        self.assertEqual(self.client.get(f"/fellowships/{self.fellowship.pk}/").status_code, 404)

    def test_fellowship_list_route_is_not_available(self):
        self.client.force_login(self.admin)

        self.assertEqual(self.client.get("/fellowships/").status_code, 404)

    def test_gm_can_create_a_prefilled_fellowship_gathering(self):
        FellowshipMembership.objects.create(
            fellowship=self.fellowship,
            user=self.member,
            membership_type=FellowshipMembership.Type.GM,
        )
        self.client.force_login(self.member)

        response = self.client.get(self.fellowship.get_absolute_url())

        self.assertContains(
            response,
            f"{reverse('gatherings:create')}?fellowship={self.fellowship.pk}",
        )
        poll_url = f"{reverse('gatherings:schedule_create')}?fellowship={self.fellowship.pk}"
        self.assertContains(response, f'<a class="btn btn-primary" href="{poll_url}">')
        self.assertContains(response, 'id="calendar-create-gathering-modal"')

    def test_member_calendar_shows_availability_and_fellowship_gatherings(self):
        FellowshipMembership.objects.create(fellowship=self.fellowship, user=self.member)
        calendar_date = date(2026, 7, 20)
        FellowshipAvailability.objects.create(fellowship=self.fellowship, user=self.member, date=calendar_date)
        Gathering.objects.create(
            fellowship=self.fellowship,
            creator=self.admin,
            gm_name=self.admin.display_name,
            game_system="Pathfinder",
            session_name="The Crystal Caves",
            gathering_day=calendar_date,
            minimum_players=1,
            status=Gathering.Status.OPEN,
        )
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse("fellowships:calendar", kwargs={"slug": self.fellowship.slug}) + "?year=2026"
        )

        self.assertContains(response, "The Crystal Caves")
        self.assertContains(response, "1 member is available")
        self.assertContains(response, self.member.display_name)
        self.assertContains(
            response,
            f"{reverse('gatherings:create')}?fellowship={self.fellowship.pk}&amp;date=2026-07-20",
        )
        # The modal's "Find a date" choice starts a date poll for the selected day.
        self.assertContains(
            response,
            f'data-poll-url="{reverse("gatherings:schedule_create")}?fellowship={self.fellowship.pk}&amp;date=2026-07-20"',
        )

    def test_member_can_toggle_own_calendar_availability(self):
        FellowshipMembership.objects.create(fellowship=self.fellowship, user=self.member)
        self.client.force_login(self.member)
        toggle_url = reverse("fellowships:availability_toggle", kwargs={"slug": self.fellowship.slug})

        response = self.client.post(toggle_url, {"date": "2026-07-20"})

        self.assertJSONEqual(response.content, {"available": True, "count": 1})
        self.assertTrue(FellowshipAvailability.objects.filter(fellowship=self.fellowship, user=self.member).exists())
        response = self.client.post(toggle_url, {"date": "2026-07-20"})
        self.assertJSONEqual(response.content, {"available": False, "count": 0})
        self.assertFalse(FellowshipAvailability.objects.filter(fellowship=self.fellowship, user=self.member).exists())

    def test_gm_can_add_a_fixed_calendar_gathering_with_selected_members(self):
        FellowshipMembership.objects.create(
            fellowship=self.fellowship,
            user=self.member,
            membership_type=FellowshipMembership.Type.GM,
        )
        self.client.force_login(self.member)

        response = self.client.post(
            reverse("fellowships:fixed_gathering_create", kwargs={"slug": self.fellowship.slug}),
            {
                "session_name": "A fixed expedition",
                "gathering_date": "2026-07-20",
                "gathering_time": "19:30",
                "members": [
                    self.fellowship.memberships.get(user=self.admin).pk,
                    self.fellowship.memberships.get(user=self.member).pk,
                ],
            },
        )

        gathering = Gathering.objects.get(session_name="A fixed expedition")
        self.assertRedirects(response, gathering.public_url())
        self.assertEqual(gathering.status, Gathering.Status.CONFIRMED)
        self.assertEqual(gathering.gathering_day, date(2026, 7, 20))
        self.assertEqual(
            set(gathering.participations.values_list("user", flat=True)),
            {self.admin.pk, self.member.pk},
        )
        self.assertTrue(
            FellowshipActivity.objects.filter(
                fellowship=self.fellowship,
                gathering=gathering,
                event=FellowshipActivity.Event.GATHERING_CREATED,
            ).exists()
        )
        self.assertFalse(gathering.participations.filter(notifications_enabled=True).exists())

    def test_calendar_htmx_refresh_renders_current_availability(self):
        FellowshipMembership.objects.create(fellowship=self.fellowship, user=self.member)
        FellowshipAvailability.objects.create(fellowship=self.fellowship, user=self.member, date=date(2026, 7, 20))
        self.client.force_login(self.admin)

        response = self.client.get(
            reverse("fellowships:calendar", kwargs={"slug": self.fellowship.slug}) + "?year=2026",
            headers={"HX-Request": "true"},
        )

        self.assertTemplateUsed(response, "fellowships/partials/calendar_months.html")
        self.assertContains(response, 'id="fellowship-calendar-months"')
        self.assertContains(response, "1 member is available")

    def test_fellowship_page_hints_at_missing_own_availability(self):
        FellowshipMembership.objects.create(fellowship=self.fellowship, user=self.member)
        self.client.force_login(self.member)

        response = self.client.get(self.fellowship.get_absolute_url())

        self.assertEqual(response.context["own_availability_count"], 0)
        self.assertContains(response, "You have not marked any days as available yet.")
        self.assertContains(response, "data-availability-hint-empty>")
        self.assertContains(response, "data-availability-hint-filled hidden")
        self.assertContains(
            response,
            f"{reverse('fellowships:calendar', kwargs={'slug': self.fellowship.slug})}?edit=1",
        )
        # The preview calendar carries the same input switch as the full calendar.
        self.assertContains(response, "data-calendar-edit-toggle")

    def test_fellowship_page_counts_own_availability_in_the_preview_months(self):
        FellowshipMembership.objects.create(fellowship=self.fellowship, user=self.member)
        today = timezone.localdate()
        FellowshipAvailability.objects.create(fellowship=self.fellowship, user=self.member, date=today)
        # Outside the three previewed months, so it must not be counted.
        FellowshipAvailability.objects.create(
            fellowship=self.fellowship, user=self.member, date=today + timedelta(days=200)
        )
        # Another member's day is not the signed-in member's own availability either.
        FellowshipAvailability.objects.create(fellowship=self.fellowship, user=self.admin, date=today)
        self.client.force_login(self.member)

        response = self.client.get(self.fellowship.get_absolute_url())

        self.assertEqual(response.context["own_availability_count"], 1)
        # Both hint variants are rendered so the toggling script can swap them; once days
        # are marked, the count is the visible one and the call to action is hidden.
        self.assertContains(response, "data-availability-hint-empty hidden")
        self.assertContains(response, "data-availability-hint-filled>")

    def test_calendar_opens_in_input_mode_from_the_availability_hint(self):
        FellowshipMembership.objects.create(fellowship=self.fellowship, user=self.member)
        self.client.force_login(self.member)
        calendar_url = reverse("fellowships:calendar", kwargs={"slug": self.fellowship.slug})

        response = self.client.get(f"{calendar_url}?year=2026&edit=1")

        self.assertTrue(response.context["calendar_editing"])
        self.assertContains(response, "qb-calendar-editing")
        self.assertContains(response, "Click or drag across days.")
        # Paging to another year keeps the mode.
        self.assertContains(response, "?year=2027&amp;edit=1")

        response = self.client.get(f"{calendar_url}?year=2026")

        self.assertFalse(response.context["calendar_editing"])
        self.assertNotContains(response, "qb-calendar-editing")

    def test_calendar_counts_own_availability_for_the_shown_year(self):
        FellowshipMembership.objects.create(fellowship=self.fellowship, user=self.member)
        FellowshipAvailability.objects.create(fellowship=self.fellowship, user=self.member, date=date(2026, 7, 20))
        FellowshipAvailability.objects.create(fellowship=self.fellowship, user=self.member, date=date(2027, 7, 20))
        self.client.force_login(self.member)
        calendar_url = reverse("fellowships:calendar", kwargs={"slug": self.fellowship.slug})

        self.assertEqual(self.client.get(f"{calendar_url}?year=2026").context["own_availability_count"], 1)
        self.assertEqual(self.client.get(f"{calendar_url}?year=2028").context["own_availability_count"], 0)

    def test_calendar_marks_the_current_month_for_scrolling(self):
        FellowshipMembership.objects.create(fellowship=self.fellowship, user=self.member)
        self.client.force_login(self.member)
        calendar_url = reverse("fellowships:calendar", kwargs={"slug": self.fellowship.slug})
        this_year = timezone.localdate().year

        self.assertContains(self.client.get(f"{calendar_url}?year={this_year}"), "data-calendar-current-month")
        self.assertNotContains(self.client.get(f"{calendar_url}?year={this_year + 1}"), "data-calendar-current-month")

    def test_calendar_is_not_available_to_non_members(self):
        self.client.force_login(self.other_user)

        response = self.client.get(reverse("fellowships:calendar", kwargs={"slug": self.fellowship.slug}))

        self.assertEqual(response.status_code, 404)

    def test_public_fellowship_is_visible_without_membership(self):
        response = self.client.get(self.fellowship.get_absolute_url())
        self.assertContains(response, "This Fellowship is private")
        self.assertContains(response, "Log in")
        self.assertContains(response, "Request access")

        self.fellowship.is_public = True
        self.fellowship.save(update_fields=["is_public"])
        response = self.client.get(self.fellowship.get_absolute_url())
        self.assertContains(response, self.fellowship.name)

    def test_access_request_mails_each_admin_separately(self):
        """Admins must not see one another's addresses in To:."""
        second_admin = get_user_model().objects.create_user(
            username="quartermaster",
            email="quartermaster@example.org",
            password="pw",
        )
        FellowshipMembership.objects.create(
            fellowship=self.fellowship,
            user=second_admin,
            membership_type=FellowshipMembership.Type.ADMIN,
        )
        self.client.force_login(self.member)

        self.client.post(reverse("fellowships:request_access", kwargs={"slug": self.fellowship.slug}))

        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            sorted(recipient for message in mail.outbox for recipient in message.to),
            sorted([self.admin.email, second_admin.email]),
        )
        for message in mail.outbox:
            self.assertEqual(len(message.to), 1)

    def test_member_can_request_and_admin_can_approve_access(self):
        self.client.force_login(self.member)
        request_url = reverse("fellowships:request_access", kwargs={"slug": self.fellowship.slug})

        response = self.client.get(request_url)
        self.assertContains(response, "Request access to Lantern Company")

        # An off-site next is ignored; a local one (the poll the request came from) is honoured.
        response = self.client.post(request_url, {"next": "https://evil.example/"})
        self.assertRedirects(response, self.fellowship.get_absolute_url())
        response = self.client.post(request_url, {"next": "/gatherings/join/poll/"})
        self.assertRedirects(response, "/gatherings/join/poll/", fetch_redirect_response=False)
        access_request = FellowshipAccessRequest.objects.get(fellowship=self.fellowship, user=self.member)
        self.assertEqual(access_request.status, FellowshipAccessRequest.Status.PENDING)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.admin.email])
        self.assertIn("New access request for Lantern Company", mail.outbox[0].subject)

        self.client.force_login(self.admin)
        response = self.client.get(self.fellowship.get_absolute_url())
        self.assertContains(response, "1 new access request")
        self.assertContains(response, reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}))

        response = self.client.post(
            reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}),
            {"action": "approve_access_request", "access_request_id": access_request.pk},
        )

        self.assertRedirects(response, reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}))
        access_request.refresh_from_db()
        self.assertEqual(access_request.status, FellowshipAccessRequest.Status.APPROVED)
        self.assertEqual(access_request.resolved_by, self.admin)
        self.assertTrue(FellowshipMembership.objects.filter(fellowship=self.fellowship, user=self.member).exists())

    def test_admin_can_change_fellowship_visibility(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}),
            {"action": "save_visibility", "is_public": "on"},
        )

        self.assertRedirects(response, reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}))
        self.fellowship.refresh_from_db()
        self.assertTrue(self.fellowship.is_public)
        self.assertTrue(
            FellowshipActivity.objects.filter(
                fellowship=self.fellowship,
                event=FellowshipActivity.Event.CREATED,
                actor=self.admin,
            ).exists()
        )

    def test_invite_control_on_detail_page_is_for_admins_of_open_fellowships(self):
        FellowshipMembership.objects.create(
            fellowship=self.fellowship, user=self.member, membership_type=FellowshipMembership.Type.GM
        )
        detail_url = self.fellowship.get_absolute_url()

        self.client.force_login(self.admin)
        response = self.client.get(detail_url)
        self.assertTrue(response.context["can_invite"])
        self.assertContains(response, 'id="invite-member-modal"')

        self.client.force_login(self.member)
        self.assertFalse(self.client.get(detail_url).context["can_invite"])

        self.fellowship.closed_at = timezone.now()
        self.fellowship.save()
        self.client.force_login(self.admin)
        self.assertFalse(self.client.get(detail_url).context["can_invite"])

    def test_detail_page_invite_sends_the_email_invitation(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("fellowships:invite", kwargs={"slug": self.fellowship.slug}),
            {"invite-email": " Vale@Example.com "},
        )

        self.assertRedirects(response, self.fellowship.get_absolute_url())
        invitation = FellowshipInvitation.objects.get(fellowship=self.fellowship)
        self.assertEqual((invitation.email, invitation.invited_by), ("vale@example.com", self.admin))
        self.assertEqual(mail.outbox[0].to, ["vale@example.com"])
        self.assertTrue(
            FellowshipActivity.objects.filter(
                fellowship=self.fellowship, event=FellowshipActivity.Event.INVITATION_CREATED
            ).exists()
        )

    def test_detail_page_invite_is_refused_to_non_admins_and_closed_fellowships(self):
        invite_url = reverse("fellowships:invite", kwargs={"slug": self.fellowship.slug})
        FellowshipMembership.objects.create(
            fellowship=self.fellowship, user=self.member, membership_type=FellowshipMembership.Type.GM
        )
        self.client.force_login(self.member)
        self.assertEqual(self.client.post(invite_url, {"invite-email": "vale@example.com"}).status_code, 404)

        self.fellowship.closed_at = timezone.now()
        self.fellowship.save()
        self.client.force_login(self.admin)
        response = self.client.post(invite_url, {"invite-email": "vale@example.com"})

        self.assertRedirects(response, self.fellowship.get_absolute_url())
        self.assertFalse(FellowshipInvitation.objects.exists())
        self.assertEqual(mail.outbox, [])

    def test_detail_page_invite_over_htmx_shows_errors_in_the_modal_and_redirects_on_success(self):
        invite_url = reverse("fellowships:invite", kwargs={"slug": self.fellowship.slug})
        self.client.force_login(self.admin)

        response = self.client.post(invite_url, {"invite-email": "not-an-address"}, HTTP_HX_REQUEST="true")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["invite_form"].errors)
        self.assertFalse(FellowshipInvitation.objects.exists())

        response = self.client.post(invite_url, {"invite-email": "vale@example.com"}, HTTP_HX_REQUEST="true")
        self.assertEqual(response["HX-Redirect"], self.fellowship.get_absolute_url())
        self.assertEqual(FellowshipInvitation.objects.get().email, "vale@example.com")

    def test_invite_modal_creates_one_share_link_and_shows_it_again(self):
        link_url = reverse("fellowships:invite_link", kwargs={"slug": self.fellowship.slug})
        self.client.force_login(self.admin)

        response = self.client.post(link_url, HTTP_HX_REQUEST="true")
        invitation = FellowshipInvitation.objects.get(fellowship=self.fellowship)
        self.assertTrue(invitation.is_link_invitation)
        self.assertTrue(response.context["share_link_created"])
        self.assertEqual(
            response.context["share_url"],
            f"http://testserver{reverse('fellowships:accept', kwargs={'token': invitation.token})}",
        )
        self.assertEqual(
            FellowshipActivity.objects.filter(event=FellowshipActivity.Event.INVITATION_CREATED).count(), 1
        )

        response = self.client.post(link_url, HTTP_HX_REQUEST="true")
        self.assertFalse(response.context["share_link_created"])
        self.assertEqual(response.context["share_link"], invitation)
        self.assertEqual(FellowshipInvitation.objects.count(), 1)

        invitation.revoked_at = timezone.now()
        invitation.save()
        response = self.client.post(link_url, HTTP_HX_REQUEST="true")
        self.assertTrue(response.context["share_link_created"])
        self.assertEqual(FellowshipInvitation.objects.filter(revoked_at__isnull=True).count(), 1)

    def test_share_link_is_post_only_for_admins_of_open_fellowships(self):
        link_url = reverse("fellowships:invite_link", kwargs={"slug": self.fellowship.slug})
        FellowshipMembership.objects.create(
            fellowship=self.fellowship, user=self.member, membership_type=FellowshipMembership.Type.GM
        )
        self.client.force_login(self.member)
        self.assertEqual(self.client.post(link_url).status_code, 404)

        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(link_url).status_code, 405)
        response = self.client.post(link_url)
        self.assertRedirects(
            response,
            f"{reverse('fellowships:manage', kwargs={'pk': self.fellowship.pk})}#invitations",
            fetch_redirect_response=False,
        )
        self.assertEqual(FellowshipInvitation.objects.count(), 1)

        self.fellowship.closed_at = timezone.now()
        self.fellowship.save()
        FellowshipInvitation.objects.all().delete()
        self.assertRedirects(self.client.post(link_url), self.fellowship.get_absolute_url())
        self.assertFalse(FellowshipInvitation.objects.exists())

    def test_email_invitation_is_delivered_and_email_bound(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}),
            {"action": "email_invite", "email": self.member.email},
        )

        self.assertRedirects(response, reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}))
        invitation = FellowshipInvitation.objects.get(fellowship=self.fellowship)
        self.assertEqual(mail.outbox[0].to, [self.member.email])
        self.assertEqual(mail.outbox[0].alternatives[0].mimetype, "text/html")
        self.assertIn("Accept invitation", mail.outbox[0].alternatives[0].content)

        self.client.force_login(self.other_user)
        response = self.client.get(reverse("fellowships:accept", kwargs={"token": invitation.token}))
        self.assertRedirects(response, reverse("base:landing"))
        self.assertFalse(FellowshipMembership.objects.filter(fellowship=self.fellowship, user=self.other_user).exists())

        self.client.force_login(self.member)
        response = self.client.post(reverse("fellowships:accept", kwargs={"token": invitation.token}))
        self.assertRedirects(response, self.fellowship.get_absolute_url())
        self.assertTrue(
            FellowshipMembership.objects.filter(
                fellowship=self.fellowship,
                user=self.member,
                membership_type=FellowshipMembership.Type.VISITOR,
            ).exists()
        )
        invitation.refresh_from_db()
        self.assertEqual(invitation.accepted_by, self.member)

    def test_email_invitation_registers_activates_and_joins_the_recipient(self):
        invitation = FellowshipInvitation.objects.create(
            fellowship=self.fellowship,
            invited_by=self.admin,
            email="invitee@example.com",
        )
        registration_url = f"{reverse('django_registration_register')}?invitation={invitation.token}"

        response = self.client.get(reverse("fellowships:accept", kwargs={"token": invitation.token}))
        self.assertRedirects(response, registration_url)
        response = self.client.get(registration_url)
        self.assertContains(response, "You have been invited to join Lantern Company")
        self.assertContains(response, "invitee@example.com")
        self.assertContains(response, f"/accounts/login/?next=/fellowships/invite/{invitation.token}/")

        response = self.client.post(
            registration_url,
            {
                "username": "new-invitee",
                "name": "New Invitee",
                "email": "different@example.com",
                "password1": "strong-invite-password",
                "password2": "strong-invite-password",
            },
        )
        self.assertRedirects(response, reverse("django_registration_complete"))
        invited_user = get_user_model().objects.get(username="new-invitee")
        self.assertEqual(invited_user.email, invitation.email)
        self.assertFalse(invited_user.is_active)
        invitation.refresh_from_db()
        self.assertEqual(invitation.registration_user, invited_user)

        activation_url = next(line for line in mail.outbox[-1].body.splitlines() if "/accounts/activate/" in line)
        self.assertEqual(mail.outbox[-1].alternatives[0].mimetype, "text/html")
        self.assertIn("Activate account", mail.outbox[-1].alternatives[0].content)
        activation_key = parse_qs(urlparse(activation_url).query)["activation_key"][0]
        response = self.client.post(reverse("django_registration_activate"), {"activation_key": activation_key})

        self.assertRedirects(response, self.fellowship.get_absolute_url())
        invited_user.refresh_from_db()
        invitation.refresh_from_db()
        self.assertTrue(invited_user.is_active)
        self.assertEqual(invitation.accepted_by, invited_user)
        self.assertIsNone(invitation.registration_user)
        self.assertTrue(FellowshipMembership.objects.filter(fellowship=self.fellowship, user=invited_user).exists())
        self.assertEqual(self.client.get(self.fellowship.get_absolute_url()).status_code, 200)

    def test_share_link_registers_activates_and_joins_the_new_user(self):
        invitation = FellowshipInvitation.objects.create(fellowship=self.fellowship, invited_by=self.admin)
        registration_url = f"{reverse('django_registration_register')}?invitation={invitation.token}"

        self.client.post(
            registration_url,
            {
                "username": "linked-invitee",
                "name": "Linked Invitee",
                "email": "linked@example.com",
                "password1": "strong-invite-password",
                "password2": "strong-invite-password",
            },
        )
        activation_url = next(line for line in mail.outbox[-1].body.splitlines() if "/accounts/activate/" in line)
        activation_key = parse_qs(urlparse(activation_url).query)["activation_key"][0]
        response = self.client.post(reverse("django_registration_activate"), {"activation_key": activation_key})

        linked_user = get_user_model().objects.get(username="linked-invitee")
        self.assertRedirects(response, self.fellowship.get_absolute_url())
        self.assertTrue(FellowshipMembership.objects.filter(fellowship=self.fellowship, user=linked_user).exists())

    def test_share_link_can_be_accepted_by_multiple_users(self):
        invitation = FellowshipInvitation.objects.create(fellowship=self.fellowship, invited_by=self.admin)
        invitation_url = reverse("fellowships:accept", kwargs={"token": invitation.token})

        self.client.force_login(self.member)
        response = self.client.post(invitation_url)
        self.assertRedirects(response, self.fellowship.get_absolute_url())

        self.client.force_login(self.other_user)
        response = self.client.post(invitation_url)
        self.assertRedirects(response, self.fellowship.get_absolute_url())

        invitation.refresh_from_db()
        self.assertTrue(invitation.is_valid)
        self.assertIsNone(invitation.accepted_at)
        self.assertTrue(FellowshipMembership.objects.filter(fellowship=self.fellowship, user=self.member).exists())
        self.assertTrue(FellowshipMembership.objects.filter(fellowship=self.fellowship, user=self.other_user).exists())

    def test_share_link_can_be_revoked_and_closed_fellowship_rejects_it(self):
        self.client.force_login(self.admin)
        self.client.post(
            reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}),
            {"action": "link_invite"},
        )
        invitation = FellowshipInvitation.objects.get(fellowship=self.fellowship)
        self.client.post(
            reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}),
            {"action": "revoke_invite", "invitation_id": invitation.pk},
        )
        invitation.refresh_from_db()
        self.assertFalse(invitation.is_valid)

        invitation = FellowshipInvitation.objects.create(fellowship=self.fellowship, invited_by=self.admin)
        self.client.post(reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}), {"action": "close"})
        self.client.force_login(self.member)
        response = self.client.get(reverse("fellowships:accept", kwargs={"token": invitation.token}))
        self.assertRedirects(response, reverse("base:landing"))

    def test_manage_page_shows_compact_share_link_with_creator_copy_and_revocation(self):
        invitation = FellowshipInvitation.objects.create(fellowship=self.fellowship, invited_by=self.admin)
        self.client.force_login(self.admin)

        response = self.client.get(reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}))

        self.assertContains(response, f"/fellowships/invite/{invitation.token[:12]}...")
        self.assertContains(response, "data-copy-value")
        self.assertContains(response, "Created by mira")

        self.client.post(
            reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}),
            {"action": "revoke_invite", "invitation_id": invitation.pk},
        )
        response = self.client.get(reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}))
        self.assertContains(response, "Revoked")

    def test_only_admin_can_manage_and_last_admin_must_remain_admin(self):
        FellowshipMembership.objects.create(fellowship=self.fellowship, user=self.member)
        self.client.force_login(self.member)
        self.assertEqual(
            self.client.get(reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk})).status_code, 404
        )

        self.client.force_login(self.admin)
        admin_membership = FellowshipMembership.objects.get(fellowship=self.fellowship, user=self.admin)
        self.client.post(
            reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}),
            {
                "action": "change_member_type",
                "membership_id": admin_membership.pk,
                "membership_type": FellowshipMembership.Type.PLAYER,
            },
        )
        admin_membership.refresh_from_db()
        self.assertEqual(admin_membership.membership_type, FellowshipMembership.Type.ADMIN)

        member_membership = FellowshipMembership.objects.get(fellowship=self.fellowship, user=self.member)
        self.client.post(
            reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}),
            {
                "action": "change_member_type",
                "membership_id": member_membership.pk,
                "membership_type": FellowshipMembership.Type.GM,
            },
        )
        member_membership.refresh_from_db()
        self.assertEqual(member_membership.membership_type, FellowshipMembership.Type.GM)

        self.client.post(
            reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}),
            {
                "action": "change_member_type",
                "membership_id": member_membership.pk,
                "membership_type": FellowshipMembership.Type.ADMIN,
            },
        )
        self.client.post(
            reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}),
            {
                "action": "change_member_type",
                "membership_id": admin_membership.pk,
                "membership_type": FellowshipMembership.Type.PLAYER,
            },
        )
        admin_membership.refresh_from_db()
        self.assertEqual(admin_membership.membership_type, FellowshipMembership.Type.PLAYER)

        response = self.client.get(self.fellowship.get_absolute_url())
        self.assertContains(response, "Player")
        self.assertContains(response, "Admin")

    def test_fellowship_gathering_activity_is_visible_in_profile_feed(self):
        FellowshipMembership.objects.create(fellowship=self.fellowship, user=self.member)
        gathering = Gathering.objects.create(
            creator=self.admin,
            fellowship=self.fellowship,
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
        )
        participation = Participation.objects.create(gathering=gathering, user=self.member, nickname="Ash")
        notification_service.notify(gathering, "participant_joined", participation=participation)

        self.assertTrue(
            FellowshipActivity.objects.filter(
                fellowship=self.fellowship,
                gathering=gathering,
                event=FellowshipActivity.Event.PARTICIPANT_JOINED,
                actor=self.member,
            ).exists()
        )
        self.client.force_login(self.member)
        response = self.client.get(reverse("base:landing"))
        self.assertContains(response, "Fellowship Activity")
        self.assertContains(response, "Misty Vale")

    def test_gathering_cards_show_details_without_an_image(self):
        self.fellowship.is_public = True
        self.fellowship.save(update_fields=["is_public"])
        gathering = Gathering.objects.create(
            creator=self.admin,
            fellowship=self.fellowship,
            gm_name="Mira",
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_date=timezone.now() + timedelta(days=10),
            registration_deadline=timezone.now() + timedelta(days=5),
            minimum_players=2,
            maximum_players=4,
            location="The Green Dragon",
        )
        Participation.objects.create(gathering=gathering, user=self.member, nickname="Ash")

        response = self.client.get(self.fellowship.get_absolute_url())

        self.assertContains(response, f'<a class="qb-row" href="{gathering.public_url()}">')
        self.assertContains(response, "Dragonbane, Mira")
        self.assertContains(response, "1 / 4 players")
        self.assertContains(response, "The Green Dragon")

    def test_public_fellowship_shows_date_poll_links_only_to_members(self):
        # A poll link can admit new members, so a public page must not hand it to visitors.
        self.fellowship.is_public = True
        self.fellowship.save(update_fields=["is_public"])
        poll = Gathering.objects.create(
            creator=self.admin,
            fellowship=self.fellowship,
            game_system="Mothership",
            session_name="Dead Planet",
            minimum_players=2,
            status=Gathering.Status.SCHEDULING,
        )
        FellowshipActivity.objects.create(
            fellowship=self.fellowship,
            actor=self.admin,
            gathering=poll,
            event=FellowshipActivity.Event.GATHERING_CREATED,
        )
        FellowshipMembership.objects.create(fellowship=self.fellowship, user=self.member)

        anonymous_response = self.client.get(self.fellowship.get_absolute_url())
        self.client.force_login(self.other_user)
        visitor_response = self.client.get(self.fellowship.get_absolute_url())
        self.client.force_login(self.member)
        member_response = self.client.get(self.fellowship.get_absolute_url())

        for response in (anonymous_response, visitor_response):
            self.assertContains(response, "Dead Planet")
            self.assertNotContains(response, poll.public_url())
        self.assertContains(member_response, poll.public_url())

    def test_authenticated_creator_can_associate_a_joined_fellowship(self):
        self.client.force_login(self.admin)
        gathering_date = timezone.localtime(timezone.now() + timedelta(days=10))
        response = self.client.post(
            reverse("gatherings:create"),
            {
                "session_name": "Ravenland",
                "fellowship": self.fellowship.pk,
                "gathering_date_day": gathering_date.strftime("%Y-%m-%d"),
                "gathering_time": gathering_date.strftime("%H:%M"),
            },
        )
        gathering = Gathering.objects.get(session_name="Ravenland")
        self.assertRedirects(response, gathering.public_url())
        self.assertEqual(gathering.fellowship, self.fellowship)
        self.assertTrue(
            FellowshipActivity.objects.filter(
                fellowship=self.fellowship,
                gathering=gathering,
                event=FellowshipActivity.Event.GATHERING_CREATED,
            ).exists()
        )

    def test_admin_can_upload_image_shown_on_card_and_detail_heading(self):
        media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media_root)
        image = SimpleUploadedFile(
            "lantern-company.gif",
            b"GIF87a\x01\x00\x01\x00\x80\x01\x00\x00\x00\x00\xff\xff\xff,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;",
            content_type="image/gif",
        )
        self.client.force_login(self.admin)

        with self.settings(MEDIA_ROOT=media_root):
            response = self.client.post(
                reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}),
                {"action": "save_image", "image": image},
            )
            self.assertRedirects(response, reverse("fellowships:manage", kwargs={"pk": self.fellowship.pk}))
            self.fellowship.refresh_from_db()
            self.assertTrue(self.fellowship.image)

            profile_response = self.client.get(reverse("base:landing"))
            detail_response = self.client.get(self.fellowship.get_absolute_url())

        self.assertContains(profile_response, "/media/cache/")
        self.assertContains(profile_response, "qb-row-media")
        self.assertContains(detail_response, "/media/cache/")
        self.assertContains(detail_response, "qb-page-header-media")

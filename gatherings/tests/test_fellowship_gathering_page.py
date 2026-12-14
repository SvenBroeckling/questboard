from datetime import datetime, time, timedelta
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from fellowships.models import Fellowship, FellowshipMembership

from ..models import Gathering, NotificationEvent
from ..services import notification_service
from ..views import GatheringManagement
from .utils import FellowshipPollFixtures

# One POST per manage action, with data that would change the gathering if it were allowed.
MANAGE_POSTS = {
    "save_settings": {"gm_name": "Intruder", "minimum_players": 1},
    "save_optional_info": {"session_name": "Taken over", "game_system": "Other"},
    "save_status": {"status": Gathering.Status.SCHEDULING},
    "discard_scheduling": {},
    "confirm_suggestion": {},
    "remove_suggestion": {},
    "add_date_suggestions": {
        "admin_suggestions-TOTAL_FORMS": "1",
        "admin_suggestions-INITIAL_FORMS": "0",
        "admin_suggestions-0-date": "2031-01-01",
    },
    "save_discord_settings": {"post_to_discord": "on"},
    "announce_discord": {"post_to_discord": "on"},
    "delete": {"confirmation": "delete"},
}


@override_settings(ADMINS=[])
class FellowshipGatheringPageTests(FellowshipPollFixtures, TestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.second_gm = get_user_model().objects.create_user(username="oren", email="oren@example.com", password="pw")
        # Admin of another Fellowship: no rights here.
        cls.other_admin = get_user_model().objects.create_user(username="ines", email="ines@example.com", password="pw")
        Fellowship.create_for_user(user=cls.other_admin, name="Other Company")
        FellowshipMembership.objects.create(
            fellowship=cls.fellowship, user=cls.second_gm, membership_type=FellowshipMembership.Type.GM
        )

    def test_the_gathering_lives_inside_its_fellowship_and_old_links_lead_there(self):
        page = reverse(
            "fellowships:gathering", kwargs={"slug": self.fellowship.slug, "public_hash": self.poll.public_hash}
        )
        self.assertEqual(self.poll.public_url(), page)
        self.assertEqual(self.poll.admin_url(), f"{page}#manage")

        old_join = reverse("gatherings:participate", kwargs={"public_hash": self.poll.public_hash})
        self.assertRedirects(self.client.get(f"{old_join}?utm=discord"), f"{page}?utm=discord", 302)
        wrong_slug = reverse(
            "fellowships:gathering", kwargs={"slug": "elsewhere", "public_hash": self.poll.public_hash}
        )
        self.assertRedirects(self.client.get(f"{wrong_slug}?utm=discord"), f"{page}?utm=discord", 302)

        # The admin link grants nothing any more: it leads to the page and runs no action.
        old_admin = reverse("gatherings:admin", kwargs={"admin_hash": self.poll.admin_hash})
        self.assertRedirects(self.client.get(old_admin), page, 302)
        self.client.post(old_admin, {"action": "delete", "confirmation": "delete"})
        self.assertTrue(Gathering.objects.filter(pk=self.poll.pk).exists())

    def test_gatherings_without_a_fellowship_keep_their_links(self):
        gathering = Gathering.objects.create(session_name="Open table", game_system="Custom RPG", minimum_players=1)
        self.assertEqual(gathering.public_url(), f"/gatherings/join/{gathering.public_hash}/")
        self.assertEqual(self.client.get(gathering.public_url()).status_code, 200)
        self.assertContains(self.client.get(gathering.admin_url()), "Private administration link")
        hijack = reverse(
            "fellowships:gathering", kwargs={"slug": self.fellowship.slug, "public_hash": gathering.public_hash}
        )
        self.assertRedirects(self.client.get(hijack), gathering.public_url(), 302)

    def test_only_fellowship_admins_and_gms_manage_the_gathering(self):
        for label, user in {
            "anonymous": None,
            "outsider": self.outsider,
            "player": self.player,
            "admin of another Fellowship": self.other_admin,
        }.items():
            with self.subTest(label):
                self.client.logout()
                if user:
                    self.client.force_login(user)
                page = self.client.get(self.poll.public_url())
                self.assertNotContains(page, 'id="manage"')
                for action, data in MANAGE_POSTS.items():
                    data = {"action": action, "suggestion_id": self.first.pk, **data}
                    response = self.client.post(self.poll.public_url(), data)
                    self.assertEqual(response.status_code, 403, action)
                self.poll.refresh_from_db()
                self.assertEqual(self.poll.session_name, "Crypt")
                self.assertEqual(self.poll.status, Gathering.Status.SCHEDULING)
                self.assertEqual(self.poll.date_suggestions.count(), 2)
        self.assertEqual(set(MANAGE_POSTS), GatheringManagement.ACTIONS)

        for user in (self.gm, self.second_gm):
            with self.subTest(user.username):
                self.client.force_login(user)
                page = self.client.get(self.poll.public_url())
                self.assertContains(page, 'id="manage"')
                self.assertNotContains(page, self.poll.admin_hash)
                response = self.client.post(
                    self.poll.public_url(),
                    {"action": "save_optional_info", "session_name": f"Crypt of {user.username}", "game_system": "X"},
                )
                # Panel forms return to the Manage tab.
                self.assertRedirects(response, f"{self.poll.public_url()}#manage", fetch_redirect_response=False)
                self.poll.refresh_from_db()
                self.assertEqual(self.poll.session_name, f"Crypt of {user.username}")

    def test_managers_get_gathering_and_manage_tabs(self):
        tab_list = 'role="tablist"'
        gathering_panel = '<div id="gathering" class="qb-tab-panel" role="tabpanel" aria-labelledby="tab-gathering">'
        manage_panel = '<section id="manage" class="qb-tab-panel" role="tabpanel" aria-labelledby="tab-manage" hidden>'
        for user in (None, self.outsider, self.player):
            with self.subTest(user and user.username):
                self.client.logout()
                if user:
                    self.client.force_login(user)
                response = self.client.get(self.poll.public_url())
                self.assertNotContains(response, tab_list)
                self.assertNotContains(response, "qb-tab-panel")
        open_table = Gathering.objects.create(session_name="Open table", game_system="Custom RPG", minimum_players=1)
        self.assertNotContains(self.client.get(open_table.public_url()), tab_list)

        # Managers open on the Gathering tab, with the poll's date picking on it.
        self.client.force_login(self.gm)
        response = self.client.get(self.poll.public_url())
        self.assertContains(response, tab_list)
        self.assertContains(response, gathering_panel)
        self.assertContains(response, manage_panel)
        self.assertContains(response, 'value="confirm_suggestion"')
        content = response.content.decode()
        self.assertLess(content.index('value="confirm_suggestion"'), content.index(manage_panel))

        # A panel form with errors renders on the Manage tab, no JS needed.
        response = self.client.post(self.poll.public_url(), {"action": "save_settings", "minimum_players": "-1"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, 'id="tab-manage" href="#manage" role="tab" aria-controls="manage" aria-selected="true"'
        )
        self.assertContains(response, manage_panel.replace(" hidden>", ">"))
        self.assertContains(response, gathering_panel.replace(">", " hidden>"))
        self.assertContains(response, "is-invalid")

    def test_managers_edit_the_poll_dates_on_the_manage_tab(self):
        manage_panel = '<section id="manage" class="qb-tab-panel"'
        self.poll.participations.create(nickname="ash").date_selections.create(suggestion=self.first)
        self.client.force_login(self.second_gm)

        # The Gathering tab confirms dates and links to the dates panel, which adds and removes them.
        content = self.client.get(self.poll.public_url()).content.decode()
        manage_at = content.index(manage_panel)
        self.assertLess(content.index('value="confirm_suggestion"'), manage_at)
        self.assertLess(content.index('href="#poll-dates"'), manage_at)
        self.assertGreater(content.index('id="poll-dates"'), manage_at)
        self.assertGreater(content.index('value="add_date_suggestions"'), manage_at)
        self.assertEqual(content.count('id="add-date-suggestions"'), 1)
        # Only a date with votes asks before it goes.
        self.assertIn(f'data-bs-target="#remove-suggestion-{self.first.pk}-modal"', content)
        self.assertIn("1 person voted for this date. The vote is lost when you remove it.", content)
        self.assertIn(f'type="submit" form="remove-suggestion-{self.second.pk}"', content)
        self.assertNotIn(f'id="remove-suggestion-{self.second.pk}-modal"', content)

        added = self.client.post(
            self.poll.public_url(),
            {
                "action": "add_date_suggestions",
                "admin_suggestions-TOTAL_FORMS": "1",
                "admin_suggestions-INITIAL_FORMS": "0",
                "admin_suggestions-0-date": (self.first_day + timedelta(days=5)).isoformat(),
                "admin_suggestions-0-time": "19:30",
            },
        )
        removed = self.client.post(
            self.poll.public_url(), {"action": "remove_suggestion", "suggestion_id": self.first.pk}
        )

        for response in (added, removed):
            self.assertRedirects(response, f"{self.poll.public_url()}#manage", fetch_redirect_response=False)
        self.assertEqual(
            list(self.poll.date_suggestions.values_list("date", "time")),
            [(self.second.date, None), (self.first_day + timedelta(days=5), time(19, 30))],
        )

        # New dates with errors render on the Manage tab, no JS needed.
        response = self.client.post(
            self.poll.public_url(),
            {
                "action": "add_date_suggestions",
                "admin_suggestions-TOTAL_FORMS": "1",
                "admin_suggestions-INITIAL_FORMS": "0",
                "admin_suggestions-0-date": "not a date",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["manage_tab_active"])
        self.assertContains(response, "is-invalid")

    def test_a_confirmed_poll_names_its_other_dates(self):
        other_box = "Other dates were"
        self.assertNotContains(self.client.get(self.poll.public_url()), other_box)
        third = self.poll.date_suggestions.create(date=self.first_day + timedelta(days=2), time=time(18, 0))
        self.client.force_login(self.gm)
        self.client.post(self.poll.public_url(), {"action": "confirm_suggestion", "suggestion_id": self.second.pk})

        self.client.logout()
        response = self.client.get(self.poll.public_url())

        self.assertContains(response, other_box)
        self.assertEqual(list(response.context["other_poll_dates"]), [self.first, third])

        # A poll with one date had no others.
        self.first.delete()
        third.delete()
        self.assertNotContains(self.client.get(self.poll.public_url()), other_box)

    def test_other_dates_stay_right_after_the_date_changes_in_the_settings(self):
        third = self.poll.date_suggestions.create(date=self.first_day + timedelta(days=2), time=time(18, 0))
        self.client.force_login(self.gm)
        self.client.post(self.poll.public_url(), {"action": "confirm_suggestion", "suggestion_id": self.second.pk})
        self.poll.refresh_from_db()
        self.assertEqual(self.poll.confirmed_suggestion, self.second)

        # The manager moves the gathering onto the day of another suggestion.
        self.poll.gathering_date = datetime.combine(third.date, third.time)
        self.poll.save()
        response = self.client.get(self.poll.public_url())
        self.assertEqual(list(response.context["other_poll_dates"]), [self.first, third])

        # Gatherings confirmed before the field existed still leave out the suggestion on their date.
        Gathering.objects.filter(pk=self.poll.pk).update(confirmed_suggestion=None)
        response = self.client.get(self.poll.public_url())
        self.assertEqual(list(response.context["other_poll_dates"]), [self.first, self.second])

    def test_the_poll_panel_says_whose_poll_it_is_to_other_managers(self):
        admin = get_user_model().objects.create_user(username="kesh", email="kesh@example.com", password="pw")
        FellowshipMembership.objects.create(
            fellowship=self.fellowship, user=admin, membership_type=FellowshipMembership.Type.ADMIN
        )
        started = "mira started this date poll. You can still confirm a date, because you are"
        for user, note in (
            (self.gm, None),
            (self.second_gm, f"{started} a GM of Lantern Company."),
            (admin, f"{started} an admin of Lantern Company."),
        ):
            with self.subTest(user.username):
                self.client.force_login(user)
                response = self.client.get(self.poll.public_url())
                if note:
                    self.assertContains(response, note)
                else:
                    self.assertNotContains(response, "started this date poll")
        # Without a creator, the GM name stands in.
        Gathering.objects.filter(pk=self.poll.pk).update(creator=None, gm_name="Old Mira")
        self.assertContains(self.client.get(self.poll.public_url()), "Old Mira started this date poll.")

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    @patch("gatherings.services.requests.post")
    def test_the_confirm_modal_says_what_confirming_does(self, post):
        post.return_value = Mock()
        notified = self.poll.participations.create(nickname="ash", email="ash@example.com", notifications_enabled=True)
        quiet = self.poll.participations.create(nickname="quiet")
        other = self.poll.participations.create(nickname="other", email="o@example.com", notifications_enabled=True)
        notified.date_selections.create(suggestion=self.first)
        quiet.date_selections.create(suggestion=self.first)
        other.date_selections.create(suggestion=self.second)
        self.client.force_login(self.second_gm)

        response = self.client.get(self.poll.public_url())
        self.assertContains(response, f'data-bs-target="#confirm-suggestion-{self.first.pk}"')
        self.assertContains(response, f'id="confirm-suggestion-{self.first.pk}"')
        self.assertContains(response, "2 people voted for this date and stay in the party.")
        self.assertContains(response, "1 other person leaves the party and gets no mail.")
        self.assertContains(response, "1 of them gets a mail with a calendar invitation.")
        self.assertContains(response, "The others did not switch on mail notifications.")
        self.assertContains(response, "Nothing is posted on Discord.")

        # With Discord switched on, the Fellowship webhook posts the confirmation.
        Gathering.objects.filter(pk=self.poll.pk).update(post_to_discord=True)
        response = self.client.get(self.poll.public_url())
        self.assertContains(response, "A message on Discord says that the gathering is confirmed.")

        # The modal's form confirms, and the mails match what it said.
        self.client.post(self.poll.public_url(), {"action": "confirm_suggestion", "suggestion_id": self.first.pk})
        self.assertEqual([message.to for message in mail.outbox], [["ash@example.com"]])
        self.assertEqual(post.call_count, 1)

        # Confirmed once, a reopened poll sends nothing on the next confirmation.
        Gathering.objects.filter(pk=self.poll.pk).update(status=Gathering.Status.SCHEDULING)
        response = self.client.get(self.poll.public_url())
        self.assertContains(response, "This gathering was confirmed once before")
        self.assertNotContains(response, "A message on Discord says")

    def test_managers_confirm_a_date_and_delete_on_the_page(self):
        voter = self.poll.participations.create(user=self.player, nickname="ash")
        voter.date_selections.create(suggestion=self.second)
        self.poll.participations.create(nickname="no vote")
        self.client.force_login(self.second_gm)

        response = self.client.post(
            self.poll.public_url(), {"action": "confirm_suggestion", "suggestion_id": self.second.pk}
        )

        self.assertRedirects(response, self.poll.public_url())
        self.poll.refresh_from_db()
        self.assertEqual(self.poll.status, Gathering.Status.CONFIRMED)
        self.assertEqual(self.poll.gathering_day, self.second.date)
        self.assertEqual(list(self.poll.participations.values_list("nickname", flat=True)), ["ash"])

        response = self.client.post(self.poll.public_url(), {"action": "delete", "confirmation": "delete"})

        self.assertRedirects(response, self.fellowship.get_absolute_url())
        self.assertFalse(Gathering.objects.filter(pk=self.poll.pk).exists())

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", SITE_URL="https://questboard.example"
    )
    @patch("gatherings.services.requests.post")
    def test_discord_mail_and_calendar_link_to_the_page(self, post):
        post.return_value = Mock()
        page = f"http://testserver{self.poll.public_url()}"
        Gathering.objects.filter(pk=self.poll.pk).update(
            post_to_discord=True, status=Gathering.Status.CONFIRMED, gathering_day=self.first.date
        )
        self.poll.refresh_from_db()
        self.poll.participations.create(nickname="ash", email="ash@example.com", notifications_enabled=True)

        notification_service.notify(
            self.poll, NotificationEvent.Event.CONFIRMED, request=self.client.get("/").wsgi_request
        )

        embed = post.call_args.kwargs["json"]["embeds"][0]
        self.assertEqual(embed["url"], page)
        # Participant mails build their links from SITE_URL, not from the request.
        self.assertIn(f"https://questboard.example{self.poll.public_url()}", mail.outbox[0].body)
        ical = self.client.get(reverse("gatherings:calendar", args=[self.poll.public_hash])).content.decode()
        self.assertIn(self.poll.public_url(), ical.replace("\r\n ", ""))

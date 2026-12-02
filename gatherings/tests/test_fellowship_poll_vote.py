from unittest.mock import Mock, patch

from django.test import TestCase
from django.urls import reverse

from fellowships.models import Fellowship, FellowshipAvailability

from ..models import Gathering, Participation, SchedulingDateSelection
from .utils import FELLOWSHIP_WEBHOOK, FellowshipPollFixtures

HTMX = {"HTTP_HX_REQUEST": "true"}


class FellowshipPollVoteTests(FellowshipPollFixtures, TestCase):
    def vote(self, *suggestions, gathering=None):
        """Send the vote list's state: exactly these dates ticked."""
        gathering = gathering or self.poll
        url = reverse("gatherings:poll_vote", args=[gathering.public_hash])
        return self.client.post(url, {"date_suggestions": [suggestion.pk for suggestion in suggestions]}, **HTMX)

    @patch("gatherings.services.requests.post")
    def test_member_votes_with_one_tap_and_untaps_again(self, post):
        post.return_value = Mock()
        Gathering.objects.filter(pk=self.poll.pk).update(post_to_discord=True)
        self.client.force_login(self.player)

        response = self.vote(self.first)

        self.assertTemplateUsed(response, "gatherings/partials/poll_votes.html")
        self.assertTrue(response.context["poll_saved"])
        participation = Participation.objects.get(gathering=self.poll, user=self.player)
        self.assertEqual(participation.nickname, "ash")
        self.assertEqual(list(participation.date_selections.values_list("suggestion", flat=True)), [self.first.pk])
        self.assertEqual(post.call_args.args[0], FELLOWSHIP_WEBHOOK)

        self.vote(self.first, self.second)
        self.assertEqual(participation.date_selections.count(), 2)

        # A tap only changes its own date, whatever else the sending page still had ticked.
        url = reverse("gatherings:poll_vote", args=[self.poll.public_hash])
        self.client.post(url, {"suggestion": self.first.pk}, **HTMX)
        self.assertEqual(list(participation.date_selections.values_list("suggestion", flat=True)), [self.second.pk])

        self.vote()

        self.assertFalse(participation.date_selections.exists())
        self.assertTrue(Participation.objects.filter(pk=participation.pk).exists())
        self.assertEqual(post.call_count, 1)

    def test_select_all_sets_every_date_or_none_in_one_request(self):
        self.client.force_login(self.player)
        url = reverse("gatherings:poll_vote", args=[self.poll.public_hash])
        page = self.client.get(self.poll.public_url())
        self.assertContains(page, f'data-select-all-url="{url}"')

        # The ticks the page sends along do not matter, only all_dates does.
        response = self.client.post(url, {"all_dates": "1", "date_suggestions": [self.first.pk]}, **HTMX)

        self.assertTrue(response.context["poll_saved"])
        participation = Participation.objects.get(gathering=self.poll, user=self.player)
        self.assertCountEqual(
            participation.date_selections.values_list("suggestion", flat=True), [self.first.pk, self.second.pk]
        )
        self.assertContains(response, 'id="poll-votes"')

        self.client.post(url, {"all_dates": "0", "date_suggestions": [self.first.pk]}, **HTMX)

        self.assertFalse(participation.date_selections.exists())
        self.assertTrue(Participation.objects.filter(pk=participation.pk).exists())

        public_poll = Gathering.objects.create(
            session_name="Open poll", game_system="Custom RPG", minimum_players=1, status=Gathering.Status.SCHEDULING
        )
        public_poll.date_suggestions.create(date=self.first_day)
        self.client.logout()
        page = self.client.get(public_poll.public_url())
        self.assertContains(page, "data-select-all-date-suggestions")
        self.assertNotContains(page, "data-select-all-url")

    def test_only_members_vote_on_fellowship_polls(self):
        cases = {"anonymous": None, "outsider": self.outsider}
        for label, user in cases.items():
            with self.subTest(label):
                if user:
                    self.client.force_login(user)
                response = self.vote(self.first)
                self.assertTrue(response.context["poll_error"])
                self.assertEqual(response["HX-Trigger"], "qb:vote-refused")

                response = self.client.post(
                    self.poll.public_url(), {"nickname": f"guest-{label}", "date_suggestions": [self.first.pk]}
                )
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].non_field_errors())
                self.client.logout()
        self.assertFalse(Participation.objects.filter(gathering=self.poll).exists())

        other_poll = Gathering.objects.create(
            session_name="Open poll", game_system="Custom RPG", minimum_players=1, status=Gathering.Status.SCHEDULING
        )
        suggestion = other_poll.date_suggestions.create(date=self.first_day)
        self.client.force_login(self.outsider)
        self.vote(suggestion, gathering=other_poll)
        self.assertTrue(SchedulingDateSelection.objects.filter(suggestion=suggestion).exists())

    def test_member_votes_for_the_days_marked_free_in_the_calendar(self):
        FellowshipAvailability.objects.create(fellowship=self.fellowship, user=self.player, date=self.second.date)
        self.client.force_login(self.player)

        response = self.client.get(self.poll.public_url())

        options = [choice.data for choice in response.context["vote_form"]["date_suggestions"]]
        self.assertEqual([option["is_free"] for option in options], [False, True])
        self.assertTrue(response.context["can_vote_free_days"])

        response = self.client.post(reverse("gatherings:poll_vote_free_days", args=[self.poll.public_hash]), **HTMX)

        participation = Participation.objects.get(gathering=self.poll, user=self.player)
        self.assertEqual(list(participation.date_selections.values_list("suggestion", flat=True)), [self.second.pk])
        self.assertFalse(response.context["can_vote_free_days"])

    def test_poll_page_offers_each_visitor_their_way_in(self):
        Participation.objects.create(gathering=self.poll, user=self.player, nickname="ash")

        self.client.force_login(self.gm)
        context = self.client.get(self.poll.public_url()).context
        self.assertTrue(context["can_edit_gathering"])
        self.assertEqual(context["missing_members"], [self.gm])

        self.client.force_login(self.player)
        self.assertFalse(self.client.get(self.poll.public_url()).context["can_edit_gathering"])

        self.client.force_login(self.outsider)
        access = self.client.get(self.poll.public_url()).context["fellowship_poll"]
        self.assertNotIn("missing_members", self.client.get(self.poll.public_url()).context)
        self.assertEqual(access["join_url"], "")
        self.assertIn(f"next={self.poll.public_url()}".replace("/", "%2F"), access["access_request_url"])

        Fellowship.objects.filter(pk=self.fellowship.pk).update(poll_links_admit_members=True)
        access = self.client.get(self.poll.public_url()).context["fellowship_poll"]
        self.assertEqual(access["join_url"], reverse("fellowships:join", args=[self.fellowship.slug]))
        self.assertEqual(access["join_gathering"], self.poll.public_hash)

        self.client.logout()
        access = self.client.get(self.poll.public_url()).context["fellowship_poll"]
        self.assertIn(reverse("django_registration_register"), access["register_url"])
        self.assertIn(reverse("login"), access["login_url"])

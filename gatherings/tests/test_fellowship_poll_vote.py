from unittest.mock import Mock, patch

from django.test import TestCase
from django.urls import reverse

from fellowships.models import Fellowship, FellowshipAvailability

from ..models import Gathering, Participation, SchedulingDateSelection
from .utils import FELLOWSHIP_WEBHOOK, FellowshipPollFixtures

HTMX = {"HTTP_HX_REQUEST": "true"}


class FellowshipPollVoteTests(FellowshipPollFixtures, TestCase):
    def toggle(self, suggestion, gathering=None):
        gathering = gathering or self.poll
        url = reverse("gatherings:poll_vote_toggle", args=[gathering.public_hash, suggestion.pk])
        return self.client.post(url, **HTMX)

    @patch("gatherings.services.requests.post")
    def test_member_votes_with_one_tap_and_untaps_again(self, post):
        post.return_value = Mock()
        Gathering.objects.filter(pk=self.poll.pk).update(post_to_discord=True)
        self.client.force_login(self.player)

        response = self.toggle(self.first)

        self.assertTemplateUsed(response, "gatherings/partials/poll_votes.html")
        participation = Participation.objects.get(gathering=self.poll, user=self.player)
        self.assertEqual(participation.nickname, "ash")
        self.assertTrue(participation.date_selections.filter(suggestion=self.first).exists())
        self.assertEqual([row["count"] for row in response.context["vote_rows"]], [1, 0])
        self.assertEqual(post.call_args.args[0], FELLOWSHIP_WEBHOOK)

        response = self.toggle(self.first)

        self.assertFalse(participation.date_selections.exists())
        self.assertTrue(Participation.objects.filter(pk=participation.pk).exists())
        self.assertEqual(post.call_count, 1)

    def test_only_members_vote_on_fellowship_polls(self):
        cases = {"anonymous": None, "outsider": self.outsider}
        for label, user in cases.items():
            with self.subTest(label):
                if user:
                    self.client.force_login(user)
                response = self.toggle(self.first)
                self.assertTrue(response.context["poll_error"])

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
        self.toggle(suggestion, gathering=other_poll)
        self.assertTrue(SchedulingDateSelection.objects.filter(suggestion=suggestion).exists())

    def test_member_votes_for_the_days_marked_free_in_the_calendar(self):
        FellowshipAvailability.objects.create(fellowship=self.fellowship, user=self.player, date=self.second.date)
        self.client.force_login(self.player)

        response = self.client.get(self.poll.public_url())

        self.assertEqual([row["is_free"] for row in response.context["vote_rows"]], [False, True])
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
        self.assertEqual(context["fellowship_poll"]["missing_members"], [self.gm])

        self.client.force_login(self.player)
        self.assertFalse(self.client.get(self.poll.public_url()).context["can_edit_gathering"])

        self.client.force_login(self.outsider)
        access = self.client.get(self.poll.public_url()).context["fellowship_poll"]
        self.assertNotIn("missing_members", access)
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

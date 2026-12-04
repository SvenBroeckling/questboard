import re
import shutil
import tempfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from sorl.thumbnail import get_thumbnail

from fellowships.models import Fellowship, FellowshipActivity, FellowshipAvailability, FellowshipMembership
from fellowships.services import ACTIVITY_PAGE_SIZE, MAX_RESTORED_ACTIVITY_PAGES
from gatherings.models import Gathering, Participation
from profiles.models import RPGSystemSuggestion

TINY_GIF = (
    b"GIF87a\x01\x00\x01\x00\x80\x01\x00\x00\x00\x00\xff\xff\xff,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)


class LandingViewTests(TestCase):
    def test_guest_sees_registration_prompt(self):
        response = self.client.get(reverse("base:landing"))

        self.assertContains(response, "Registration is optional")
        self.assertNotIn("upcoming_gatherings", response.context)
        # The example poll in the hero: three upcoming evenings, Thursday to Saturday.
        demo_dates = [row["date"] for row in response.context["demo_dates"]]
        self.assertEqual([day.weekday() for day in demo_dates], [3, 4, 5])
        self.assertGreater(demo_dates[0], timezone.localdate())

    def test_fellowship_cards_report_the_users_own_upcoming_availability(self):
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
        marked = Fellowship.create_for_user(user=user, name="Lantern Company")
        unmarked = Fellowship.create_for_user(user=user, name="Quiet Company")
        FellowshipMembership.objects.create(fellowship=marked, user=other_user)
        today = timezone.localdate()
        FellowshipAvailability.objects.create(fellowship=marked, user=user, date=today)
        FellowshipAvailability.objects.create(fellowship=marked, user=user, date=today + timedelta(days=5))
        # Past days and other members' days are not this user's upcoming availability.
        FellowshipAvailability.objects.create(fellowship=marked, user=user, date=today - timedelta(days=1))
        FellowshipAvailability.objects.create(fellowship=marked, user=other_user, date=today)

        self.client.force_login(user)
        response = self.client.get(reverse("base:landing"))

        counts = {
            membership.fellowship.name: membership.own_availability_count
            for membership in response.context["my_fellowships"]
        }
        self.assertEqual(counts, {marked.name: 2, unmarked.name: 0})
        # The two annotations join different relations; neither may inflate the other.
        self.assertEqual(
            {membership.fellowship.name: membership.member_count for membership in response.context["my_fellowships"]},
            {marked.name: 2, unmarked.name: 1},
        )
        self.assertContains(response, "2 days marked as available")
        self.assertContains(response, "No availability marked")

    def test_dashboard_lists_own_and_attended_gatherings_soonest_first(self):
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
        today = timezone.localdate()
        later = Gathering.objects.create(
            creator=user,
            game_system="Dragonbane",
            session_name="Misty Vale",
            gathering_day=today + timedelta(days=7),
            minimum_players=2,
        )
        attending = Gathering.objects.create(
            creator=other_user,
            game_system="Mothership",
            session_name="Cold Orbit",
            gathering_day=today,
            minimum_players=2,
            status=Gathering.Status.CONFIRMED,
        )
        Participation.objects.create(gathering=attending, user=user, nickname="Mira")
        poll = Gathering.objects.create(
            creator=user,
            game_system="Mothership",
            session_name="Date Poll",
            minimum_players=2,
            status=Gathering.Status.SCHEDULING,
        )
        past = Gathering.objects.create(
            creator=user,
            game_system="Mausritter",
            session_name="Old Session",
            gathering_day=today - timedelta(days=1),
            minimum_players=2,
        )
        Gathering.objects.create(
            creator=other_user,
            game_system="Mothership",
            session_name="Not Mine",
            gathering_day=today + timedelta(days=8),
            minimum_players=2,
        )

        self.client.force_login(user)
        response = self.client.get(reverse("base:landing"))

        # Dated gatherings first, soonest on top; undated polls after them.
        self.assertEqual(list(response.context["upcoming_gatherings"]), [attending, later, poll])
        self.assertEqual(list(response.context["past_gatherings"]), [past])
        self.assertContains(response, later.public_url())
        self.assertNotContains(response, later.admin_url())
        self.assertContains(response, attending.public_url())
        self.assertNotContains(response, attending.admin_url())
        self.assertContains(response, "Organizing")
        self.assertContains(response, "Attending")
        self.assertContains(response, "qb-chip--confirmed")
        self.assertContains(response, "Show 1 Past Gathering")

    def test_gathering_rows_show_the_gathering_image_else_the_fellowship_image(self):
        media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media_root)
        user = get_user_model().objects.create_user(username="mira", email="mira@example.com", password="secret-pass")
        day = timezone.localdate() + timedelta(days=3)

        with self.settings(MEDIA_ROOT=media_root):
            fellowship = Fellowship.create_for_user(user=user, name="Lantern Company")
            fellowship.image = SimpleUploadedFile("lantern.gif", TINY_GIF, content_type="image/gif")
            fellowship.save()
            own_image = Gathering.objects.create(
                creator=user,
                fellowship=fellowship,
                game_system="Mothership",
                session_name="Cold Orbit",
                gathering_day=day,
                minimum_players=2,
                image=SimpleUploadedFile("orbit.gif", TINY_GIF, content_type="image/gif"),
            )
            Gathering.objects.create(
                creator=user,
                fellowship=fellowship,
                game_system="Dragonbane",
                session_name="Misty Vale",
                gathering_day=day,
                minimum_players=2,
            )
            Gathering.objects.create(
                creator=user, game_system="Mausritter", session_name="Plain Poll", minimum_players=2
            )

            self.client.force_login(user)
            content = self.client.get(reverse("base:landing")).content.decode()
            gathering_thumb = get_thumbnail(own_image.image, "180x180", crop="center").url
            fellowship_thumb = get_thumbnail(fellowship.image, "180x180", crop="center").url

        rows = {
            re.search(r'qb-row-title">([^<]+)<', row).group(1): row
            for row in content.split("<li>")
            if "qb-gathering-row" in row
        }
        self.assertIn(gathering_thumb, rows["Cold Orbit"])
        self.assertNotIn(fellowship_thumb, rows["Cold Orbit"])
        self.assertIn(fellowship_thumb, rows["Misty Vale"])
        # Both sources declare the displayed size, not the 2x thumbnail size.
        self.assertIn('width="90" height="90"', rows["Cold Orbit"])
        self.assertIn('width="90" height="90"', rows["Misty Vale"])
        # Neither image: the date tile stands alone, without the d20 placeholder.
        self.assertNotIn("<img", rows["Plain Poll"])
        self.assertIn("qb-date-tile", rows["Plain Poll"])

    def test_dashboard_queries_do_not_grow_with_the_number_of_gatherings(self):
        user = get_user_model().objects.create_user(username="mira", email="mira@example.com", password="secret-pass")
        game_master = get_user_model().objects.create_user(
            username="ash", email="ash@example.com", password="secret-pass"
        )
        fellowship = Fellowship.create_for_user(user=game_master, name="Lantern Company")
        FellowshipMembership.objects.create(fellowship=fellowship, user=user)
        self.client.force_login(user)

        def add_gatherings():
            # One the user organizes, one waiting for an answer; both render the fellowship.
            for creator in (user, game_master):
                Gathering.objects.create(
                    creator=creator,
                    fellowship=fellowship,
                    game_system="Dragonbane",
                    session_name="Misty Vale",
                    minimum_players=2,
                )

        def count_queries():
            with CaptureQueriesContext(connection) as queries:
                self.client.get(reverse("base:landing"))
            return len(queries)

        add_gatherings()
        baseline = count_queries()
        add_gatherings()
        add_gatherings()
        self.assertEqual(count_queries(), baseline)

    def test_past_gatherings_panel_is_deep_linked(self):
        user = get_user_model().objects.create_user(username="mira", email="mira@example.com", password="secret-pass")
        Gathering.objects.create(
            creator=user,
            game_system="Dragonbane",
            session_name="Past Gathering",
            minimum_players=2,
            gathering_day=timezone.localdate() - timedelta(days=1),
        )
        self.client.force_login(user)

        collapsed = self.client.get(reverse("base:landing"))
        self.assertFalse(collapsed.context["show_past_gatherings"])
        self.assertContains(collapsed, 'aria-expanded="false"')

        expanded = self.client.get(reverse("base:landing"), {"past": "1"})
        self.assertTrue(expanded.context["show_past_gatherings"])
        self.assertContains(expanded, 'aria-expanded="true"')
        self.assertContains(expanded, 'class="collapse show"')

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

    def test_authenticated_user_sees_clickable_activity_from_all_fellowships(self):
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
        first_fellowship = Fellowship.create_for_user(user=other_user, name="Lantern Company")
        second_fellowship = Fellowship.create_for_user(user=other_user, name="Silver Stag")
        unrelated_fellowship = Fellowship.create_for_user(user=other_user, name="Hidden Hand")
        FellowshipMembership.objects.create(fellowship=first_fellowship, user=user)
        FellowshipMembership.objects.create(fellowship=second_fellowship, user=user)
        gathering = Gathering.objects.create(
            creator=other_user,
            fellowship=second_fellowship,
            game_system="Dragonbane",
            session_name="Misty Vale",
            minimum_players=2,
        )
        FellowshipActivity.objects.create(
            fellowship=first_fellowship,
            actor=other_user,
            event=FellowshipActivity.Event.MEMBER_JOINED,
        )
        FellowshipActivity.objects.create(
            fellowship=second_fellowship,
            gathering=gathering,
            actor=other_user,
            event=FellowshipActivity.Event.GATHERING_CREATED,
        )
        FellowshipActivity.objects.create(
            fellowship=unrelated_fellowship,
            actor=other_user,
            event=FellowshipActivity.Event.MEMBER_JOINED,
        )

        self.client.force_login(user)
        response = self.client.get(reverse("base:landing"))

        self.assertContains(response, "Fellowship Activity")
        self.assertContains(response, first_fellowship.name)
        self.assertContains(response, second_fellowship.name)
        self.assertNotContains(response, unrelated_fellowship.name)
        self.assertContains(response, first_fellowship.get_absolute_url())
        self.assertContains(response, gathering.public_url())

    def test_authenticated_user_sees_their_fellowships_on_the_landing_page(self):
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        fellowship = Fellowship.create_for_user(user=user, name="Lantern Company")

        self.client.force_login(user)
        response = self.client.get(reverse("base:landing"))

        self.assertContains(response, "My Fellowships")
        self.assertContains(response, fellowship.name)
        self.assertContains(response, fellowship.get_absolute_url())
        self.assertContains(response, "Admin")
        self.assertContains(response, reverse("fellowships:create"))

    def test_fellowship_activity_uses_paginated_htmx_feed(self):
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        fellowship = Fellowship.create_for_user(user=user, name="Lantern Company")
        for _ in range(6):
            FellowshipActivity.objects.create(
                fellowship=fellowship,
                actor=user,
                event=FellowshipActivity.Event.MEMBER_JOINED,
            )

        self.client.force_login(user)
        landing_response = self.client.get(reverse("base:landing"))
        activity_response = self.client.get(
            reverse("profiles:fellowship_activity"), {"page": 2}, HTTP_HX_REQUEST="true"
        )

        self.assertEqual(landing_response.context["fellowship_activity_page"].paginator.count, 7)
        self.assertContains(landing_response, "Show more activity")
        self.assertTemplateUsed(activity_response, "profiles/partials/fellowship_activity_feed.html")
        self.assertEqual(activity_response.context["fellowship_activity_page"].number, 2)
        self.assertNotContains(activity_response, "Show more activity")

    def test_landing_activity_feed_honours_the_activity_page_parameter(self):
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        fellowship = Fellowship.create_for_user(user=user, name="Lantern Company")
        for _ in range(11):
            FellowshipActivity.objects.create(
                fellowship=fellowship,
                actor=user,
                event=FellowshipActivity.Event.MEMBER_JOINED,
            )

        self.client.force_login(user)
        response = self.client.get(reverse("base:landing"), {"activity_page": 2})

        # The landing page embeds the same feed, so it deep-links the same way.
        self.assertEqual(response.context["fellowship_activity_page"].number, 2)
        self.assertEqual(len(response.context["fellowship_activity_items"]), 10)
        self.assertContains(response, 'data-activity-page="2"')

    def test_landing_activity_page_parameter_is_clamped(self):
        user = get_user_model().objects.create_user(username="mira", email="mira@example.com", password="secret-pass")
        fellowship = Fellowship.create_for_user(user=user, name="Lantern Company")
        FellowshipActivity.objects.bulk_create(
            FellowshipActivity(fellowship=fellowship, actor=user, event=FellowshipActivity.Event.MEMBER_JOINED)
            for _ in range(79)
        )
        self.client.force_login(user)

        # Junk and negatives mean page 1, not "load everything": Paginator's own
        # get_page() would send both to the *last* page.
        for value in ("not-a-number", "0", "-3", ""):
            with self.subTest(activity_page=value):
                response = self.client.get(reverse("base:landing"), {"activity_page": value})
                self.assertEqual(response.context["fellowship_activity_page"].number, 1)
                self.assertEqual(len(response.context["fellowship_activity_items"]), ACTIVITY_PAGE_SIZE)

        # One link restores at most a few pages; the reader can click on from there.
        response = self.client.get(reverse("base:landing"), {"activity_page": 9999})
        self.assertEqual(
            len(response.context["fellowship_activity_items"]), MAX_RESTORED_ACTIVITY_PAGES * ACTIVITY_PAGE_SIZE
        )
        self.assertContains(response, "Show more activity")

    def test_waiting_for_you_lists_unanswered_fellowship_gatherings(self):
        user = get_user_model().objects.create_user(username="mira", email="mira@example.com", password="secret-pass")
        game_master = get_user_model().objects.create_user(
            username="ash", email="ash@example.com", password="secret-pass"
        )
        fellowship = Fellowship.create_for_user(user=game_master, name="Lantern Company")
        FellowshipMembership.objects.create(fellowship=fellowship, user=user)
        outsider_fellowship = Fellowship.create_for_user(user=game_master, name="Hidden Hand")

        def gathering(name, **kwargs):
            return Gathering.objects.create(
                creator=kwargs.pop("creator", game_master),
                fellowship=kwargs.pop("fellowship", fellowship),
                game_system="Dragonbane",
                session_name=name,
                minimum_players=2,
                **kwargs,
            )

        unanswered = gathering("Misty Vale", gathering_day=timezone.localdate() + timedelta(days=7))
        poll = gathering("Date Poll", status=Gathering.Status.SCHEDULING)
        joined = gathering("Joined Quest")
        Participation.objects.create(gathering=joined, user=user, nickname="Mira")
        gathering("Own Quest", creator=user)
        gathering("Cancelled Quest", status=Gathering.Status.CANCELLED)
        gathering("Old Quest", gathering_day=timezone.localdate() - timedelta(days=1))
        gathering("Elsewhere", fellowship=outsider_fellowship)

        self.client.force_login(user)
        response = self.client.get(reverse("base:landing"))

        self.assertEqual(list(response.context["waiting_gatherings"]), [unanswered, poll])
        self.assertContains(response, "Waiting for you")
        self.assertContains(response, unanswered.public_url())

    def test_waiting_for_you_says_when_more_gatherings_are_waiting(self):
        user = get_user_model().objects.create_user(username="mira", email="mira@example.com", password="secret-pass")
        game_master = get_user_model().objects.create_user(
            username="ash", email="ash@example.com", password="secret-pass"
        )
        fellowship = Fellowship.create_for_user(user=game_master, name="Lantern Company")
        FellowshipMembership.objects.create(fellowship=fellowship, user=user)
        for number in range(5):
            Gathering.objects.create(
                creator=game_master,
                fellowship=fellowship,
                game_system="Dragonbane",
                session_name=f"Poll {number}",
                minimum_players=2,
                status=Gathering.Status.SCHEDULING,
            )
        self.client.force_login(user)
        hint = "More gatherings are waiting for you."

        self.assertNotContains(self.client.get(reverse("base:landing")), hint)

        Gathering.objects.create(
            creator=game_master,
            fellowship=fellowship,
            game_system="Dragonbane",
            session_name="Poll 5",
            minimum_players=2,
            status=Gathering.Status.SCHEDULING,
        )
        response = self.client.get(reverse("base:landing"))

        self.assertEqual(len(response.context["waiting_gatherings"]), 5)
        self.assertContains(response, hint)

    def test_landing_lists_public_fellowships_and_profiles(self):
        public_user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
            is_public=True,
        )
        private_user = get_user_model().objects.create_user(
            username="ash",
            email="ash@example.com",
            password="secret-pass",
        )
        public_fellowship = Fellowship.create_for_user(user=public_user, name="Lantern Company", is_public=True)
        private_fellowship = Fellowship.create_for_user(user=private_user, name="Hidden Hand")

        response = self.client.get(reverse("base:landing"))

        self.assertContains(response, "Public Fellowships")
        self.assertContains(response, public_fellowship.name)
        self.assertContains(response, public_fellowship.get_absolute_url())
        self.assertNotContains(response, private_fellowship.name)
        self.assertContains(response, public_user.public_url())
        self.assertNotContains(response, private_user.public_url())

        # Signed in, the directories leave out what the user already has.
        self.client.force_login(public_user)
        response = self.client.get(reverse("base:landing"))
        self.assertEqual(list(response.context["public_fellowships"]), [])
        self.assertEqual(list(response.context["public_profiles"]), [])

    def test_landing_hides_empty_public_directories(self):
        response = self.client.get(reverse("base:landing"))

        self.assertNotContains(response, "Public Fellowships")
        self.assertNotContains(response, "Public profiles")

    def test_staff_with_suggestion_permission_sees_rpg_unlock_queue(self):
        staff = get_user_model().objects.create_user(
            username="keeper",
            email="keeper@example.com",
            password="secret-pass",
            is_staff=True,
        )
        staff.user_permissions.add(Permission.objects.get(codename="change_rpgsystemsuggestion"))
        submitter = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        suggestion = RPGSystemSuggestion.objects.create(
            submitted_by=submitter,
            suggested_name="Moonlit Realms",
        )

        self.client.force_login(staff)
        response = self.client.get(reverse("base:landing"))

        self.assertContains(response, "RPG systems to unlock")
        self.assertContains(response, suggestion.suggested_name)
        self.assertContains(
            response,
            reverse("admin:profiles_rpgsystemsuggestion_change", args=[suggestion.pk]),
        )
        self.assertContains(response, reverse("admin:profiles_rpgsystemsuggestion_changelist"))

    def test_nonstaff_does_not_see_rpg_unlock_queue(self):
        user = get_user_model().objects.create_user(
            username="mira",
            email="mira@example.com",
            password="secret-pass",
        )
        RPGSystemSuggestion.objects.create(
            submitted_by=user,
            suggested_name="Moonlit Realms",
        )
        user.user_permissions.add(Permission.objects.get(codename="change_rpgsystemsuggestion"))

        self.client.force_login(user)
        response = self.client.get(reverse("base:landing"))

        self.assertNotContains(response, "RPG systems to unlock")

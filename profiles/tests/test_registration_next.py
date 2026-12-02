from urllib.parse import parse_qs, urlencode, urlparse

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from fellowships.models import Fellowship, FellowshipInvitation, FellowshipMembership

from ..models import User

POLL_URL = "/gatherings/join/some-public-hash/"


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class RegistrationNextTests(TestCase):
    def register(self, username, query):
        url = f"{reverse('django_registration_register')}?{urlencode(query)}"
        response = self.client.post(
            url,
            {
                "username": username,
                "name": username.title(),
                "email": f"{username}@example.com",
                "password1": "strong-register-password",
                "password2": "strong-register-password",
            },
        )
        self.assertRedirects(response, reverse("django_registration_complete"))
        activation_url = next(line for line in mail.outbox[-1].body.splitlines() if "/accounts/activate/" in line)
        return parse_qs(urlparse(activation_url).query)

    def test_next_survives_registration_activation_and_login(self):
        response = self.client.get(reverse("login"), {"next": POLL_URL})
        self.assertContains(response, f"{reverse('django_registration_register')}?next=%2Fgatherings%2Fjoin%2F")

        response = self.client.get(reverse("django_registration_register"), {"next": POLL_URL})
        self.assertEqual(response.context["next_url"], POLL_URL)

        query = self.register("poll-visitor", {"next": POLL_URL})
        self.assertEqual(query["next"], [POLL_URL])
        html_href = next(
            part.split('"')[0]
            for part in mail.outbox[-1].alternatives[0].content.split('href="')[1:]
            if "/accounts/activate/" in part.split('"')[0]
        )
        html_link = urlparse(html_href.replace("&amp;", "&"))
        self.assertEqual(parse_qs(html_link.query)["next"], [POLL_URL])

        response = self.client.get(reverse("django_registration_activate"), query)
        self.assertEqual(response.context["next_url"], POLL_URL)

        response = self.client.post(
            reverse("django_registration_activate"),
            {"activation_key": query["activation_key"][0], "next": POLL_URL},
        )
        self.assertRedirects(response, POLL_URL, fetch_redirect_response=False)
        user = User.objects.get(username="poll-visitor")
        self.assertTrue(user.is_active)
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_unsafe_next_is_ignored(self):
        for index, unsafe in enumerate(["https://evil.example/poll/", "//evil.example/poll/", "javascript:alert(1)"]):
            with self.subTest(next=unsafe):
                self.client.logout()
                query = self.register(f"visitor{index}", {"next": unsafe})
                self.assertNotIn("next", query)

                response = self.client.post(
                    reverse("django_registration_activate"),
                    {"activation_key": query["activation_key"][0], "next": unsafe},
                )
                self.assertRedirects(response, reverse("django_registration_activation_complete"))

    def test_invitation_activation_honours_next(self):
        admin = User.objects.create_user(username="admin", email="admin@example.com", password="secret-pass")
        fellowship = Fellowship.create_for_user(user=admin, name="Lantern Company")
        invitation = FellowshipInvitation.objects.create(fellowship=fellowship, invited_by=admin)

        query = self.register("invitee", {"invitation": invitation.token, "next": POLL_URL})
        response = self.client.get(reverse("django_registration_activate"), query)
        response = self.client.post(
            reverse("django_registration_activate"),
            {"activation_key": query["activation_key"][0], "next": response.context["next_url"]},
        )

        self.assertRedirects(response, POLL_URL, fetch_redirect_response=False)
        self.assertTrue(FellowshipMembership.objects.filter(fellowship=fellowship, user__username="invitee").exists())

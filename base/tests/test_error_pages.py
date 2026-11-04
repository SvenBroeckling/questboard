from django.core import mail
from django.core.exceptions import SuspiciousOperation
from django.test import TestCase, override_settings
from django.urls import path

from QuestBoard.urls import handler400, handler500  # noqa: F401 - this module is the test urlconf
from QuestBoard.urls import urlpatterns as project_urlpatterns


def raise_bad_request(request):
    raise SuspiciousOperation("Intentional bad request")


urlpatterns = project_urlpatterns + [path("bad-request/", raise_bad_request)]


@override_settings(
    ROOT_URLCONF="base.tests.test_error_pages",
    DEBUG=False,
    ADMINS=[("Ops", "ops@example.org")],
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
)
class ErrorPageTests(TestCase):
    def setUp(self):
        self.client.raise_request_exception = False

    def test_test_url_raises_not_implemented_error(self):
        self.client.raise_request_exception = True

        with self.assertRaises(NotImplementedError):
            self.client.get("/500/")

    def test_server_error_renders_the_500_page_and_mails_admins(self):
        response = self.client.get("/500/")

        self.assertEqual(response.status_code, 500)
        self.assertContains(response, "Critical failure", status_code=500)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("NotImplementedError", mail.outbox[0].body)

    def test_bad_request_renders_the_400_page(self):
        response = self.client.get("/bad-request/")

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "That roll does not count", status_code=400)

    @override_settings(ALLOWED_HOSTS=["questboard.example"])
    def test_disallowed_host_still_renders_the_400_page(self):
        response = self.client.get("/", HTTP_HOST="evil.example")

        self.assertContains(response, "That roll does not count", status_code=400)

    def test_test_url_without_slash_redirects(self):
        response = self.client.get("/500")

        self.assertRedirects(response, "/500/", status_code=301, target_status_code=500)

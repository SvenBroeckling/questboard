from django.core import mail
from django.test import SimpleTestCase, override_settings

from ..mail import send_templated_mail


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SendTemplatedMailTests(SimpleTestCase):
    def test_no_recipients_sends_nothing_and_renders_nothing(self):
        """Returns before touching the templates, so the name need not exist."""
        self.assertEqual(send_templated_mail("does/not/exist", {}, []), 0)
        self.assertEqual(mail.outbox, [])

    def test_blank_recipients_are_discarded(self):
        self.assertEqual(send_templated_mail("does/not/exist", {}, ["", None]), 0)
        self.assertEqual(mail.outbox, [])

    def test_each_recipient_gets_its_own_message(self):
        sent = send_templated_mail(
            "fellowships/email/invitation",
            {"fellowship": None, "invitation_url": "https://q.example/i/1", "expires_at": None},
            ["one@example.org", "two@example.org"],
        )

        self.assertEqual(sent, 2)
        self.assertEqual([message.to for message in mail.outbox], [["one@example.org"], ["two@example.org"]])
        for message in mail.outbox:
            self.assertEqual(message.alternatives[0].mimetype, "text/html")

    def test_from_email_can_be_overridden(self):
        send_templated_mail(
            "fellowships/email/invitation",
            {"fellowship": None, "invitation_url": "https://q.example/i/1", "expires_at": None},
            ["one@example.org"],
            from_email="alerts@example.org",
        )

        self.assertEqual(mail.outbox[0].from_email, "alerts@example.org")

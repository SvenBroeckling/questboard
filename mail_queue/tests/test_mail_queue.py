from datetime import timedelta
from unittest import mock

from celery.exceptions import Retry
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from mail_queue import tasks
from mail_queue.checks import check_requeue_after, check_send_lease
from mail_queue.mails import MailAttachment, mail_context, queue_mail, queue_mail_to_each
from mail_queue.models import Attachment, Email, send_lease
from mail_queue.tasks import purge_old_emails, requeue_stale_emails, send_email
from profiles.models import User

LOCMEM = "django.core.mail.backends.locmem.EmailBackend"
INVITATION_CONTEXT = {"fellowship": None, "invitation_url": "https://q.example/i/1", "expires_at": None}


@override_settings(EMAIL_BACKEND=LOCMEM, BASE_URL="https://questboard.example")
class QueueMailTests(TestCase):
    def test_queue_mail_stores_and_sends_the_rendered_mail(self):
        email = queue_mail("fellowship_invitation", "one@example.org", context=INVITATION_CONTEXT)

        email.refresh_from_db()
        self.assertIsNotNone(email.queued_at)
        self.assertIsNotNone(email.sent_at)
        self.assertEqual(email.last_result, "")
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ["one@example.org"])
        self.assertEqual(message.subject, email.subject)
        self.assertIn("https://q.example/i/1", message.body)
        self.assertEqual(message.alternatives[0].mimetype, "text/html")
        self.assertIn("https://q.example/i/1", message.alternatives[0].content)
        self.assertTrue(message.alternatives[0].content.startswith("<!doctype html>"))

    def test_queue_mail_to_each_sends_one_mail_per_address_and_skips_blanks(self):
        sent = queue_mail_to_each(
            "fellowship_invitation", ["one@example.org", "", None, "two@example.org"], context=INVITATION_CONTEXT
        )

        self.assertEqual(sent, 2)
        self.assertEqual([message.to for message in mail.outbox], [["one@example.org"], ["two@example.org"]])

    def test_mail_context_has_absolute_urls_and_no_avatar_without_upload(self):
        user = User.objects.create_user(username="mira", email="mira@example.org", password="x")

        context = mail_context(recipient=user)

        self.assertEqual(context["base_url"], "https://questboard.example")
        self.assertTrue(context["logo_url"].startswith("https://questboard.example/static/"))
        self.assertEqual(context["user"], user)
        self.assertEqual(context["avatar_url"], "")

    def test_calendar_attachment_survives_the_queue(self):
        queue_mail(
            "fellowship_invitation",
            "one@example.org",
            context=INVITATION_CONTEXT,
            headers={"Content-class": "urn:content-classes:calendarmessage"},
            attachments=[
                MailAttachment(
                    filename="cold-orbit.ics",
                    content="BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\nEND:VCALENDAR\r\n",
                    content_type="text/calendar",
                    params={"method": "REQUEST"},
                    inline=True,
                ),
                MailAttachment(filename="notes.bin", content=b"\x00\x01", content_type="application/octet-stream"),
            ],
        )

        message = mail.outbox[0]
        self.assertEqual(message.extra_headers["Content-class"], "urn:content-classes:calendarmessage")
        invite, binary = message.attachments
        self.assertEqual(invite.get_content_type(), "text/calendar")
        self.assertEqual(invite.get_param("method"), "REQUEST")
        self.assertEqual(invite.get_filename(), "cold-orbit.ics")
        self.assertIsNone(invite.get("Content-Disposition"))
        self.assertIn("METHOD:REQUEST", invite.get_payload(decode=True).decode())
        self.assertEqual(binary.get_filename(), "notes.bin")
        self.assertEqual(binary.get_content_disposition(), "attachment")
        self.assertEqual(binary.get_payload(decode=True), b"\x00\x01")
        # The whole message serialises, attachments included.
        self.assertIn(b'method="REQUEST"', message.message().as_bytes())


@override_settings(EMAIL_BACKEND=LOCMEM, DEBUG_EMAIL=True, DEBUG_EMAIL_RECIPIENT="dev@example.org")
class DebugRedirectTests(TestCase):
    def test_debug_email_sends_to_and_reply_to_only_to_the_debug_recipient(self):
        email = queue_mail(
            "fellowship_invitation", "player@example.org", context=INVITATION_CONTEXT, reply_to="gm@example.org"
        )

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["dev@example.org"])
        self.assertEqual(mail.outbox[0].reply_to, ["dev@example.org"])
        self.assertEqual(mail.outbox[0].cc, [])
        self.assertEqual(mail.outbox[0].bcc, [])
        self.assertEqual(mail.outbox[0].recipients(), ["dev@example.org"])
        # The row keeps the real address, so the admin shows who it was meant for.
        self.assertEqual(Email.objects.get(pk=email.pk).receivers, "player@example.org")

    @override_settings(DEBUG_EMAIL_RECIPIENT="")
    def test_debug_email_without_recipient_sends_nothing_and_records_why(self):
        email = queue_mail("fellowship_invitation", "player@example.org", context=INVITATION_CONTEXT)

        self.assertEqual(mail.outbox, [])
        email.refresh_from_db()
        self.assertIsNone(email.sent_at)
        self.assertIn("DEBUG_EMAIL_RECIPIENT", email.last_result)


@override_settings(EMAIL_BACKEND=LOCMEM, MAIL_QUEUE_SEND_IMMEDIATELY=False)
class WorkerTests(TestCase):
    def test_queued_mail_is_sent_by_the_task_after_commit(self):
        with mock.patch("mail_queue.tasks.send_email.apply_async") as apply_async:
            with self.captureOnCommitCallbacks(execute=True):
                email = queue_mail("fellowship_invitation", "one@example.org", context=INVITATION_CONTEXT)

        apply_async.assert_called_once_with(args=(email.pk,), eta=None)
        self.assertEqual(mail.outbox, [])

        send_email.apply(args=(email.pk,))

        email.refresh_from_db()
        self.assertIsNotNone(email.sent_at)
        self.assertEqual(mail.outbox[0].to, ["one@example.org"])

    def test_task_does_not_send_a_mail_twice(self):
        with mock.patch("mail_queue.tasks.send_email.apply_async"):
            with self.captureOnCommitCallbacks(execute=True):
                email = queue_mail("fellowship_invitation", "one@example.org", context=INVITATION_CONTEXT)

        send_email.apply(args=(email.pk,))
        send_email.apply(args=(email.pk,))

        self.assertEqual(len(mail.outbox), 1)

    def test_failed_send_keeps_the_error_and_retries(self):
        with mock.patch("mail_queue.tasks.send_email.apply_async"):
            with self.captureOnCommitCallbacks(execute=True):
                email = queue_mail("fellowship_invitation", "one@example.org", context=INVITATION_CONTEXT)

        # Eager mode would run the retry at once, inside the lease; the worker waits 300 s.
        with (
            mock.patch.object(Email, "send", side_effect=OSError("relay down")) as send,
            mock.patch.object(send_email, "retry", side_effect=Retry()) as retry,
        ):
            result = send_email.apply(args=(email.pk,))

        self.assertEqual(send.call_count, 1)
        retry.assert_called_once_with()
        self.assertEqual(result.state, "RETRY")
        email.refresh_from_db()
        self.assertIsNone(email.sent_at)
        self.assertIn("relay down", email.last_result)

    @override_settings(EMAIL_TIMEOUT=10)
    def test_a_claimed_try_blocks_other_runs_until_the_lease_expires(self):
        with mock.patch("mail_queue.tasks.send_email.apply_async"):
            with self.captureOnCommitCallbacks(execute=True):
                email = queue_mail("fellowship_invitation", "one@example.org", context=INVITATION_CONTEXT)
        first_run, same_moment = Email.objects.get(pk=email.pk), Email.objects.get(pk=email.pk)

        self.assertTrue(first_run.claim_try())
        self.assertFalse(same_moment.claim_try())
        # A run that reads only after the claim, while the first one is still sending.
        self.assertFalse(Email.objects.get(pk=email.pk).claim_try())

        Email.objects.filter(pk=email.pk).update(last_try_at=timezone.now() - send_lease() - timedelta(seconds=1))
        self.assertTrue(Email.objects.get(pk=email.pk).claim_try())

    @override_settings(EMAIL_TIMEOUT=100)
    def test_send_lease_longer_than_the_retry_delay_is_an_error(self):
        self.assertEqual([message.id for message in check_send_lease(None)], ["mail_queue.E001"])
        with override_settings(EMAIL_TIMEOUT=10):
            self.assertEqual(check_send_lease(None), [])


@override_settings(
    EMAIL_BACKEND=LOCMEM,
    EMAIL_TIMEOUT=10,
    MAIL_QUEUE_SEND_IMMEDIATELY=False,
    MAIL_QUEUE_REQUEUE_AFTER_MINUTES=15,
    MAIL_QUEUE_MAX_REQUEUES=3,
)
class RequeueTests(TestCase):
    def _email(self, *, queued_minutes_ago=20, tried_minutes_ago=None, eta_minutes_ago=None, sent=False, requeues=0):
        now = timezone.now()
        email = Email.objects.create(receivers="one@example.org", subject="s", text="t")
        Email.objects.filter(pk=email.pk).update(
            queued_at=now - timedelta(minutes=queued_minutes_ago),
            last_try_at=now - timedelta(minutes=tried_minutes_ago) if tried_minutes_ago is not None else None,
            eta=now - timedelta(minutes=eta_minutes_ago) if eta_minutes_ago is not None else None,
            sent_at=now if sent else None,
            requeue_count=requeues,
        )
        return email

    def _requeue(self):
        with mock.patch("mail_queue.tasks.send_email.apply_async") as apply_async:
            count = requeue_stale_emails()
        return count, sorted(call.kwargs["args"][0] for call in apply_async.call_args_list)

    def test_only_stale_mails_are_requeued(self):
        never_tried = self._email()
        tried_long_ago = self._email(queued_minutes_ago=60, tried_minutes_ago=30)
        self._email(queued_minutes_ago=5)  # fresh
        self._email(tried_minutes_ago=4)  # between two Celery retries, or claimed right now
        self._email(eta_minutes_ago=-60)  # scheduled for later
        self._email(eta_minutes_ago=5)  # its eta task may still be on its way
        self._email(sent=True)
        self._email(queued_minutes_ago=2 * 24 * 60)  # failed before the window, not sent months late
        Email.objects.create(receivers="one@example.org", subject="never queued", text="t")

        count, dispatched = self._requeue()

        self.assertEqual(count, 2)
        self.assertEqual(dispatched, sorted([never_tried.pk, tried_long_ago.pk]))
        never_tried.refresh_from_db()
        self.assertEqual(never_tried.requeue_count, 1)
        self.assertGreater(never_tried.queued_at, timezone.now() - timedelta(minutes=1))

    def test_a_second_run_does_not_queue_the_same_mail_again(self):
        self._email()

        self.assertEqual(self._requeue()[0], 1)
        self.assertEqual(self._requeue(), (0, []))

    def test_overlapping_runs_claim_each_mail_once(self):
        email = self._email()
        # Another beat run claims the row after this run selected it but before its UPDATE.
        real_stale_emails, calls = tasks.stale_emails, []

        def other_run_claims_first():
            if calls:
                Email.objects.filter(pk=email.pk).update(queued_at=timezone.now(), requeue_count=1)
            calls.append(True)
            return real_stale_emails()

        with mock.patch("mail_queue.tasks.stale_emails", side_effect=other_run_claims_first):
            self.assertEqual(self._requeue(), (0, []))
        self.assertEqual(Email.objects.get(pk=email.pk).requeue_count, 1)

    def test_permanent_failures_stop_after_the_requeue_limit(self):
        email = self._email(requeues=2)

        self.assertEqual(self._requeue()[0], 1)
        Email.objects.filter(pk=email.pk).update(
            queued_at=timezone.now() - timedelta(hours=1), last_try_at=timezone.now() - timedelta(minutes=30)
        )
        self.assertEqual(self._requeue(), (0, []))

        # Queueing by hand ("Queue again" in the admin) gives it a fresh budget.
        email.refresh_from_db()
        with mock.patch("mail_queue.tasks.send_email.apply_async"):
            email.queue()
        email.refresh_from_db()
        self.assertEqual(email.requeue_count, 0)

    def test_mails_whose_retries_are_used_up_are_not_requeued(self):
        tried_again, gave_up = self._email(tried_minutes_ago=30), self._email(tried_minutes_ago=30)

        # A failing try before the last retry leaves the mail to the retry chain.
        with (
            mock.patch.object(Email, "send", side_effect=OSError("mailbox unknown")),
            mock.patch.object(send_email, "retry", side_effect=Retry()),
        ):
            send_email.apply(args=(tried_again.pk,), retries=send_email.max_retries - 1)
            send_email.apply(args=(gave_up.pk,), retries=send_email.max_retries)
        tried_again.refresh_from_db()
        gave_up.refresh_from_db()
        self.assertIsNone(tried_again.gave_up_at)
        self.assertIsNotNone(gave_up.gave_up_at)

        # Both look stale later, but only the lost task is started again.
        Email.objects.update(
            queued_at=timezone.now() - timedelta(hours=1), last_try_at=timezone.now() - timedelta(minutes=30)
        )
        self.assertEqual(self._requeue(), (1, [tried_again.pk]))

        # "Queue again" in the admin clears the mark.
        with mock.patch("mail_queue.tasks.send_email.apply_async"):
            gave_up.queue()
        gave_up.refresh_from_db()
        self.assertIsNone(gave_up.gave_up_at)

    def test_requeued_mail_is_sent_by_the_worker(self):
        email = self._email()
        self._requeue()

        send_email.apply(args=(email.pk,))

        email.refresh_from_db()
        self.assertIsNotNone(email.sent_at)
        self.assertEqual(len(mail.outbox), 1)

    def test_requeue_window_shorter_than_a_retry_gap_is_an_error(self):
        self.assertEqual(check_requeue_after(None), [])
        with override_settings(MAIL_QUEUE_REQUEUE_AFTER_MINUTES=5):
            self.assertEqual([message.id for message in check_requeue_after(None)], ["mail_queue.E002"])


@override_settings(EMAIL_BACKEND=LOCMEM, MAIL_QUEUE_KEEP_SENT_DAYS=30, MAIL_QUEUE_KEEP_UNSENT_DAYS=90)
class PurgeTests(TestCase):
    def _email(self, *, age_days, sent=True, eta_in_days=None, queued_days_ago=None):
        created = timezone.now() - timedelta(days=age_days)
        queued = timezone.now() - timedelta(days=queued_days_ago) if queued_days_ago is not None else created
        email = Email.objects.create(receivers="one@example.org", subject="s", text="t")
        email.attachments.create(filename="a.ics", content=b"x", content_type="text/calendar")
        Email.objects.filter(pk=email.pk).update(
            created_at=created,
            queued_at=queued,
            last_try_at=queued,
            sent_at=created if sent else None,
            eta=timezone.now() + timedelta(days=eta_in_days) if eta_in_days is not None else None,
        )
        return email

    def test_purge_deletes_old_sent_and_long_failed_mails_with_their_attachments(self):
        old_sent = self._email(age_days=31)
        recent_sent = self._email(age_days=29)
        old_failed = self._email(age_days=91, sent=False)
        recent_failed = self._email(age_days=31, sent=False)
        still_due = self._email(age_days=91, sent=False, eta_in_days=1)
        requeued_today = self._email(age_days=91, sent=False, queued_days_ago=0)
        kept = {recent_sent.pk, recent_failed.pk, still_due.pk, requeued_today.pk}

        self.assertEqual(purge_old_emails(), {"sent": 1, "unsent": 1})

        remaining = set(Email.objects.values_list("pk", flat=True))
        self.assertEqual(remaining, kept)
        self.assertNotIn(old_sent.pk, remaining)
        self.assertNotIn(old_failed.pk, remaining)
        self.assertEqual(set(Attachment.objects.values_list("email_id", flat=True)), kept)

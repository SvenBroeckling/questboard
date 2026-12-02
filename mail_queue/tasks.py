from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db.models import F, Q
from django.utils import timezone

from .models import SEND_RETRY_DELAY_SECONDS, Email


@shared_task(bind=True, max_retries=5, default_retry_delay=SEND_RETRY_DELAY_SECONDS)
def send_email(self, email_id):
    """Send one queued Email; retries five times, five minutes apart. The row keeps the last error.

    A run that loses the claim returns quietly: the run holding the lease sends or retries. When
    the last retry fails too, the mail is marked (gave_up_at), so requeue_stale_emails, which is
    meant for lost tasks, does not start the same failing chain again.
    """
    email = Email.objects.filter(pk=email_id, sent_at__isnull=True).first()
    if email is None:
        return
    if not email.claim_try():
        return
    if not email.deliver():
        if self.request.retries >= self.max_retries:
            Email.objects.filter(pk=email.pk, sent_at__isnull=True).update(gave_up_at=timezone.now())
        raise self.retry()


@shared_task
def purge_old_emails():
    """Delete stored mail copies (attachments included) once they are no longer needed.

    Sent mails go after MAIL_QUEUE_KEEP_SENT_DAYS. Unsent mails go after
    MAIL_QUEUE_KEEP_UNSENT_DAYS of inactivity: created, queued, tried and scheduled (eta) all
    lie before the cutoff, so their retries ended long ago and a mail re-queued from the admin
    stays. The filtered delete is the claim, so overlapping runs cannot delete anything twice
    or anything still due.
    """
    now = timezone.now()
    sent_cutoff = now - timedelta(days=settings.MAIL_QUEUE_KEEP_SENT_DAYS)
    unsent_cutoff = now - timedelta(days=settings.MAIL_QUEUE_KEEP_UNSENT_DAYS)
    _total, sent = Email.objects.filter(sent_at__lt=sent_cutoff).delete()
    _total, unsent = Email.objects.filter(
        Q(eta__isnull=True) | Q(eta__lt=unsent_cutoff),
        Q(queued_at__isnull=True) | Q(queued_at__lt=unsent_cutoff),
        Q(last_try_at__isnull=True) | Q(last_try_at__lt=unsent_cutoff),
        sent_at__isnull=True,
        created_at__lt=unsent_cutoff,
    ).delete()
    return {"sent": sent.get("mail_queue.Email", 0), "unsent": unsent.get("mail_queue.Email", 0)}


# Only mails queued within this window are re-queued automatically, so rows that failed long
# before requeue_stale_emails existed (or before a long outage) are not sent months late.
REQUEUE_WINDOW = timedelta(days=1)


def stale_emails():
    """Unsent mails whose send task is presumably lost, e.g. because Redis restarted empty.

    Queued, scheduled (eta) and last tried all lie more than MAIL_QUEUE_REQUEUE_AFTER_MINUTES
    back. That span is longer than a retry gap plus the send lease (mail_queue.E002), so a
    mail between two Celery retries or with a live claim never counts as stale. Mails whose
    send task used up its retries (gave_up_at) and mails that used up MAIL_QUEUE_MAX_REQUEUES
    are left alone; they fail for good until queued by hand.
    """
    now = timezone.now()
    cutoff = now - timedelta(minutes=settings.MAIL_QUEUE_REQUEUE_AFTER_MINUTES)
    return Email.objects.filter(
        Q(eta__isnull=True) | Q(eta__lt=cutoff),
        Q(last_try_at__isnull=True) | Q(last_try_at__lt=cutoff),
        sent_at__isnull=True,
        queued_at__lt=cutoff,
        queued_at__gte=now - REQUEUE_WINDOW,
        requeue_count__lt=settings.MAIL_QUEUE_MAX_REQUEUES,
        gave_up_at__isnull=True,
    )


@shared_task
def requeue_stale_emails():
    """Dispatch send_email again for every stale mail; returns how many were re-queued.

    Each row is claimed with a conditional UPDATE that repeats the stale filter and moves
    queued_at to now, so an overlapping run finds it fresh and cannot queue it twice.
    """
    requeued = 0
    for email_id in stale_emails().values_list("pk", flat=True):
        now = timezone.now()
        claimed = (
            stale_emails()
            .filter(pk=email_id)
            .update(queued_at=now, updated_at=now, requeue_count=F("requeue_count") + 1)
        )
        if claimed:
            send_email.apply_async(args=(email_id,))
            requeued += 1
    return requeued

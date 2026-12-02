from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .models import SEND_RETRY_DELAY_SECONDS, Email


@shared_task(bind=True, max_retries=5, default_retry_delay=SEND_RETRY_DELAY_SECONDS)
def send_email(self, email_id):
    """Send one queued Email; retries five times, five minutes apart. The row keeps the last error.

    A run that loses the claim returns quietly: the run holding the lease sends or retries.
    """
    email = Email.objects.filter(pk=email_id, sent_at__isnull=True).first()
    if email is None:
        return
    if not email.claim_try():
        return
    if not email.deliver():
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

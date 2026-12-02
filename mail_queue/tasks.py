from datetime import timedelta

from celery import shared_task
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .models import Email


@shared_task(bind=True, max_retries=5, default_retry_delay=300)
def send_email(self, email_id):
    """Send one queued Email; retries five times, five minutes apart. The row keeps the last error."""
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
    MAIL_QUEUE_KEEP_UNSENT_DAYS: their retries ended long before, so they failed for good. A
    mail scheduled for later (eta) counts from its eta. The filtered delete is the claim, so
    overlapping runs cannot delete anything twice or anything still due.
    """
    now = timezone.now()
    sent_cutoff = now - timedelta(days=settings.MAIL_QUEUE_KEEP_SENT_DAYS)
    unsent_cutoff = now - timedelta(days=settings.MAIL_QUEUE_KEEP_UNSENT_DAYS)
    _total, sent = Email.objects.filter(sent_at__lt=sent_cutoff).delete()
    _total, unsent = Email.objects.filter(
        Q(eta__isnull=True) | Q(eta__lt=unsent_cutoff),
        sent_at__isnull=True,
        created_at__lt=unsent_cutoff,
    ).delete()
    return {"sent": sent.get("mail_queue.Email", 0), "unsent": unsent.get("mail_queue.Email", 0)}

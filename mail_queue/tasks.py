from celery import shared_task

from .models import Email


@shared_task(bind=True, max_retries=5, default_retry_delay=300)
def send_email(self, email_id):
    """Send one queued Email; retries five times, five minutes apart. The row keeps the last error."""
    email = Email.objects.filter(pk=email_id).first()
    if email is None or email.sent_at is not None:
        return
    if not email.deliver():
        raise self.retry()

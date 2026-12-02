from datetime import timedelta

from django.conf import settings
from django.core.checks import Error, register

from .models import SEND_RETRY_DELAY_SECONDS, send_lease


@register()
def check_send_lease(app_configs, **kwargs):
    """The send lease (3 x EMAIL_TIMEOUT) must expire before the worker retries a failed mail."""
    if send_lease().total_seconds() < SEND_RETRY_DELAY_SECONDS:
        return []
    return [
        Error(
            f"EMAIL_TIMEOUT is too long: the mail send lease ({send_lease().total_seconds():.0f} s) "
            f"must be shorter than the retry delay ({SEND_RETRY_DELAY_SECONDS} s).",
            hint="Set EMAIL_TIMEOUT below 100 seconds.",
            id="mail_queue.E001",
        )
    ]


@register()
def check_requeue_after(app_configs, **kwargs):
    """A mail between two Celery retries must not look stale to requeue_stale_emails."""
    retry_gap = send_lease() + timedelta(seconds=SEND_RETRY_DELAY_SECONDS)
    if timedelta(minutes=settings.MAIL_QUEUE_REQUEUE_AFTER_MINUTES) > retry_gap:
        return []
    return [
        Error(
            f"MAIL_QUEUE_REQUEUE_AFTER_MINUTES is too short: it must exceed the retry delay plus the "
            f"send lease ({retry_gap.total_seconds():.0f} s), or mails between two retries get queued twice.",
            hint=f"Set MAIL_QUEUE_REQUEUE_AFTER_MINUTES to at least {int(retry_gap.total_seconds() // 60) + 1}.",
            id="mail_queue.E002",
        )
    ]

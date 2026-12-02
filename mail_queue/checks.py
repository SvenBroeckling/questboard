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

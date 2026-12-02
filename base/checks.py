from email.utils import parseaddr

from django.conf import settings
from django.core.checks import Error, Tags, Warning, register
from django.core.exceptions import ValidationError
from django.core.validators import validate_email


@register(Tags.security, deploy=True)
def check_site_url(app_configs, **kwargs):
    """``SITE_URL`` is the only source of absolute URLs outside a request.

    Celery sends participant mail with no request to build URLs from, so an
    unset value silently produces unusable links in every notification.
    """
    if settings.SITE_URL:
        return []
    return [
        Error(
            "SITE_URL is not set.",
            hint=(
                "Set SITE_URL to the site's public base URL, for example "
                "https://questboard.example. Links in notification email are "
                "built from it whenever there is no request to derive them from."
            ),
            id="base.E001",
        )
    ]


@register(Tags.security, deploy=True)
def check_secret_key(app_configs, **kwargs):
    if not settings.SECRET_KEY.startswith("django-insecure-"):
        return []
    return [
        Error(
            "SECRET_KEY is still the insecure development default.",
            hint="Generate a unique SECRET_KEY for this deployment.",
            id="base.E002",
        )
    ]


@register(Tags.security, deploy=True)
def check_admins_configured(app_configs, **kwargs):
    if settings.ADMINS:
        return []
    return [
        Warning(
            "ADMINS is empty, so server errors and admin notifications are not mailed anywhere.",
            hint='Set ADMINS, for example ADMINS="Ops <ops@example.org>".',
            id="base.W001",
        )
    ]


@register(Tags.security, deploy=True)
def check_debug_email(app_configs, **kwargs):
    """A development .env copied to production would send every mail to one inbox."""
    if not settings.DEBUG_EMAIL:
        return []
    return [
        Warning(
            "DEBUG_EMAIL is on, so every mail goes to DEBUG_EMAIL_RECIPIENT instead of its recipient.",
            hint="Set DEBUG_EMAIL=False in production.",
            id="base.W002",
        )
    ]


@register(Tags.security, deploy=True)
def check_sender_addresses(app_configs, **kwargs):
    """Catch sender addresses the SMTP server will refuse.

    Docker's ``env_file`` keeps quotes, so ``DEFAULT_FROM_EMAIL="Name <addr>"``
    arrives with the quotes and parses as one bogus address. Error mail is sent
    with ``fail_silently=True``, so without this check it just never arrives.
    """
    errors = []
    for name in ("DEFAULT_FROM_EMAIL", "SERVER_EMAIL"):
        value = getattr(settings, name)
        try:
            validate_email(parseaddr(value)[1])
        except ValidationError:
            errors.append(
                Error(
                    f"{name} is not a valid sender address: {value!r}.",
                    hint=(
                        'Use "Name <address>" or a bare address, without '
                        "surrounding quotes when the value comes from a Docker env_file."
                    ),
                    id="base.E003",
                )
            )
    return errors

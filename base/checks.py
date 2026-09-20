from django.conf import settings
from django.core.checks import Error, Tags, Warning, register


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


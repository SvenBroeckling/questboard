from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

# Discord serves webhooks from these hosts only. Restricting the field to them
# keeps the server from being used to probe addresses it can reach but the
# submitter cannot: a gathering can be created anonymously, so without this
# allowlist any visitor could point the webhook at an internal service and have
# QuestBoard issue the request for them.
DISCORD_WEBHOOK_HOSTS = frozenset(
    {
        "discord.com",
        "discordapp.com",
        "canary.discord.com",
        "ptb.discord.com",
    }
)


def validate_discord_webhook(value):
    """Allow only HTTPS webhook URLs served by Discord itself."""
    if not value:
        return

    parts = urlsplit(value)
    if parts.scheme != "https":
        raise ValidationError(_("The Discord webhook URL must use https."))

    hostname = (parts.hostname or "").lower()
    if hostname not in DISCORD_WEBHOOK_HOSTS:
        raise ValidationError(
            _("Enter a Discord webhook URL. Only %(hosts)s are accepted.")
            % {"hosts": ", ".join(sorted(DISCORD_WEBHOOK_HOSTS))}
        )

    if parts.port not in (None, 443):
        raise ValidationError(_("The Discord webhook URL must use the standard https port."))


def is_valid_discord_webhook(value):
    """Return whether ``value`` passes :func:`validate_discord_webhook`."""
    try:
        validate_discord_webhook(value)
    except ValidationError:
        return False
    return True

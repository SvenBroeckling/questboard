"""Every outbound mail goes through queue_mail().

A mail is a set of templates named after it:

    mail_queue/subject/<name>.txt   the subject line (optional when the caller passes one)
    mail_queue/text/<name>.txt      the plain-text part
    mail_queue/html/<name>.html     the HTML part (extends mail_queue/html/base.html)

Besides their own variables all three get mail_context(): ``LANGUAGE_CODE``, ``base_url``, ``logo_url``,
``recipient`` (the user the mail goes to, if known), ``user`` (the user the mail is about,
defaulting to the recipient) and ``avatar_url`` (that user's avatar, "" without one).

The parts are rendered in the active language when the mail is queued. The Email row is
queued once the surrounding transaction commits, so the worker always finds it; with
MAIL_QUEUE_SEND_IMMEDIATELY (tests, development without a worker) it is sent right away.
"""

import logging
from dataclasses import dataclass, field

from django.conf import settings
from django.db import transaction
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.utils import translation

from .models import Email

logger = logging.getLogger(__name__)

# The logo in the mail header. A PNG, because mail clients do not show SVG. Until the mail
# design ships that file, the manifest storage cannot resolve it and the favicon stands in.
MAIL_LOGO_STATIC_PATH = "img/email/questboard-mark.png"
MAIL_LOGO_FALLBACK_STATIC_PATH = "img/favicon.png"
MAIL_AVATAR_SIZE = "112x112"


@dataclass
class MailAttachment:
    """A file to attach. ``inline`` leaves out the Content-Disposition (calendar invitations)."""

    filename: str
    content: bytes | str
    content_type: str
    params: dict = field(default_factory=dict)
    inline: bool = False


def absolute_url(path):
    """``path`` (a site path or an already absolute URL) as an absolute URL on BASE_URL."""
    if path.startswith(("http://", "https://")):
        return path
    return f"{settings.BASE_URL}{path}"


def logo_url():
    try:
        return absolute_url(static(MAIL_LOGO_STATIC_PATH))
    except ValueError:
        # ManifestStaticFilesStorage raises for files that collectstatic did not see.
        return absolute_url(static(MAIL_LOGO_FALLBACK_STATIC_PATH))


def avatar_url(user):
    """Absolute URL of a square thumbnail of the user's uploaded avatar, or ""."""
    if not getattr(user, "avatar", None):
        return ""
    try:
        from sorl.thumbnail import get_thumbnail

        return absolute_url(get_thumbnail(user.avatar, MAIL_AVATAR_SIZE, crop="center").url)
    except Exception:
        logger.warning("Could not build the mail avatar for user %s", user.pk, exc_info=True)
        return ""


def mail_context(recipient=None, user=None):
    """The variables every mail template gets. M2's mail layout reads its images from here."""
    user = user or recipient
    return {
        "LANGUAGE_CODE": translation.get_language() or settings.LANGUAGE_CODE,
        "base_url": settings.BASE_URL,
        "logo_url": logo_url(),
        "recipient": recipient,
        "user": user,
        "avatar_url": avatar_url(user),
    }


def render_mail(name, context, subject=None):
    """Render subject, text and HTML of the mail ``name``; returns the three strings."""
    if subject is None:
        subject = render_to_string(f"mail_queue/subject/{name}.txt", context)
    return (
        " ".join(str(subject).split()),
        render_to_string(f"mail_queue/text/{name}.txt", context),
        render_to_string(f"mail_queue/html/{name}.html", context),
    )


def queue_mail(
    name,
    to,
    *,
    context=None,
    subject=None,
    recipient=None,
    user=None,
    reply_to="",
    headers=None,
    attachments=(),
    created_by=None,
):
    """Render the mail ``name`` for one address, store it and queue it; returns the Email.

    ``to`` is a single address: every recipient gets an Email of their own, so addresses are
    never disclosed to one another. ``subject`` overrides mail_queue/subject/<name>.txt.
    """
    context = {**mail_context(recipient=recipient, user=user), **(context or {})}
    subject, text, html = render_mail(name, context, subject)
    return queue_rendered_mail(
        to,
        subject,
        text,
        html,
        reply_to=reply_to,
        headers=headers,
        attachments=attachments,
        created_by=created_by,
    )


def queue_rendered_mail(
    to,
    subject,
    text,
    html="",
    *,
    from_email=None,
    reply_to="",
    headers=None,
    attachments=(),
    created_by=None,
):
    """Store and queue a mail whose parts are already rendered; returns the Email.

    For mails that have no template set of their own, such as the admin alerts. Everything
    else goes through queue_mail().
    """
    with transaction.atomic():
        email = Email.objects.create(
            receivers=to,
            reply_receivers=reply_to,
            from_email=from_email or settings.DEFAULT_FROM_EMAIL,
            subject=subject,
            text=text,
            html=html,
            headers=headers or {},
            created_by=created_by,
        )
        for attachment in attachments:
            content = attachment.content
            email.attachments.create(
                filename=attachment.filename,
                content=content.encode("utf-8") if isinstance(content, str) else content,
                content_type=attachment.content_type,
                params=attachment.params,
                inline=attachment.inline,
            )
    if settings.MAIL_QUEUE_SEND_IMMEDIATELY:
        # Same connection, so the uncommitted row is visible; this also keeps sending working
        # inside test transactions, where on_commit callbacks never run.
        email.queue()
    else:
        transaction.on_commit(email.queue)
    return email


def queue_mail_to_each(name, addresses, **kwargs):
    """queue_mail() once per non-empty address; returns the number of mails queued."""
    addresses = [address for address in addresses if address]
    for address in addresses:
        queue_mail(name, address, **kwargs)
    return len(addresses)

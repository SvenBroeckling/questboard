import traceback
from datetime import timedelta
from email.message import MIMEPart

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMultiAlternatives
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

# The worker retries a failed mail after this many seconds.
SEND_RETRY_DELAY_SECONDS = 300


def send_lease():
    """How long a claimed send attempt blocks other runs: three SMTP timeouts, at least 60 s.

    It must stay below SEND_RETRY_DELAY_SECONDS, or a retry would find its own lease still
    held; the mail_queue.E001 check enforces that.
    """
    return timedelta(seconds=max(60, 3 * (settings.EMAIL_TIMEOUT or 0)))


def inline_css(html):
    """Inline the <style> rules for mail clients that drop them.

    <style data-premailer="ignore"> blocks (dark mode, mobile rules) stay as they are.
    premailer drops a lowercase "<!doctype html>", which would put clients into quirks mode,
    so it is put back.
    """
    import premailer

    # allow_network=False: a <link rel="stylesheet"> is never fetched at send time.
    inlined = premailer.transform(html, disable_validation=True, allow_network=False) or html
    stripped = html.lstrip()
    if stripped[:9].lower() == "<!doctype" and inlined.lstrip()[:9].lower() != "<!doctype":
        inlined = stripped[: stripped.index(">") + 1] + "\n" + inlined
    return inlined


class EmailQuerySet(models.QuerySet):
    def queue(self):
        """Queue every email of the queryset for sending."""
        for email in self:
            email.queue()


class Email(models.Model):
    """One outbound mail: stored first, then sent by the worker (or at once, see queue()).

    Create mails through mail_queue.mails.queue_mail(), which renders the templates and
    queues the row once the surrounding transaction commits.
    """

    objects = EmailQuerySet.as_manager()

    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("created by"),
        related_name="created_emails",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    receivers = models.TextField(_("receivers"), help_text=_("Separated with commas."))
    reply_receivers = models.TextField(_("reply receivers"), help_text=_("Separated with commas."), blank=True)
    from_email = models.CharField(_("sender address"), max_length=254, default="", blank=True)
    subject = models.TextField(_("subject"))
    text = models.TextField(_("text"))
    html = models.TextField(_("HTML"), blank=True)
    headers = models.JSONField(_("extra headers"), default=dict, blank=True)
    eta = models.DateTimeField(_("send not before"), null=True, blank=True, db_index=True)
    queued_at = models.DateTimeField(_("queued at"), null=True, blank=True, db_index=True, editable=False)
    sent_at = models.DateTimeField(_("sent at"), null=True, blank=True, db_index=True)
    last_try_at = models.DateTimeField(_("last try at"), null=True, blank=True, editable=False, db_index=True)
    last_result = models.TextField(_("last result"), blank=True, editable=False)
    requeue_count = models.PositiveSmallIntegerField(
        _("automatic re-queues"),
        default=0,
        editable=False,
        help_text=_(
            "How often the mail was queued again automatically after its send task got lost. "
            "Queueing it by hand resets this."
        ),
    )
    gave_up_at = models.DateTimeField(
        _("retries used up at"),
        null=True,
        blank=True,
        editable=False,
        help_text=_(
            "The send task failed on every retry. Automatic re-queues skip this mail, because they are "
            "meant for lost tasks. Queueing it by hand clears this."
        ),
    )

    class Meta:
        ordering = ("-created_at",)
        verbose_name = _("email")
        verbose_name_plural = _("emails")

    def __str__(self):
        return f"{self.receivers}: {self.subject}"

    @staticmethod
    def _split(addresses):
        return [address.strip() for address in addresses.split(",") if address.strip()]

    @property
    def recipient_list(self):
        return self._split(self.receivers)

    @property
    def reply_recipient_list(self):
        return self._split(self.reply_receivers)

    def is_sent(self):
        return self.sent_at is not None

    def is_queued(self):
        return self.queued_at is not None

    def queue(self):
        """Hand the mail to the worker, or send it right away with MAIL_QUEUE_SEND_IMMEDIATELY.

        The row is marked queued before the task is dispatched, so a fast worker cannot mark it
        sent and then have that overwritten here. Queueing by hand gives the mail a fresh budget of
        automatic re-queues and clears gave_up_at (see tasks.requeue_stale_emails).
        """
        self.queued_at = timezone.now()
        self.sent_at = None
        self.requeue_count = 0
        self.gave_up_at = None
        self.save(update_fields=("queued_at", "sent_at", "requeue_count", "gave_up_at", "updated_at"))
        if settings.MAIL_QUEUE_SEND_IMMEDIATELY:
            self.deliver()
            return
        from .tasks import send_email

        send_email.apply_async(args=(self.pk,), eta=self.eta)

    def claim_try(self):
        """Claim the next send attempt with a conditional UPDATE; returns whether this run won.

        The claim is a lease: it succeeds only if no attempt started within send_lease(). A
        broker redelivery or a second "Queue again" that arrives while another run is still
        talking to the SMTP server therefore loses, and the mail goes out once.
        """
        now = timezone.now()
        claimed = (
            Email.objects.filter(pk=self.pk, sent_at__isnull=True)
            .filter(Q(last_try_at__isnull=True) | Q(last_try_at__lt=now - send_lease()))
            .update(last_try_at=now)
        )
        if claimed:
            self.last_try_at = now
        return bool(claimed)

    def deliver(self):
        """Send once, record the outcome and return whether the mail went out. Never raises."""
        self.last_try_at = timezone.now()
        try:
            sent = self.send()
        except Exception:
            sent = 0
            # format_exc() only knows the exception inside the except block.
            self.last_result = traceback.format_exc()
        else:
            self.last_result = "" if sent == 1 else f"send() returned {sent} without raising an exception"
        if sent == 1:
            self.sent_at = timezone.now()
        self.save(update_fields=("last_try_at", "last_result", "sent_at", "updated_at"))
        return sent == 1

    def build_message(self):
        """The EmailMultiAlternatives for this row, with the DEBUG_EMAIL redirect applied."""
        recipients, reply_to = self.recipient_list, self.reply_recipient_list
        if settings.DEBUG_EMAIL:
            if not settings.DEBUG_EMAIL_RECIPIENT:
                raise ImproperlyConfigured("DEBUG_EMAIL is on but DEBUG_EMAIL_RECIPIENT is empty; not sending.")
            recipients = [settings.DEBUG_EMAIL_RECIPIENT]
            reply_to = [settings.DEBUG_EMAIL_RECIPIENT] if reply_to else []
        message = EmailMultiAlternatives(
            self.subject,
            self.text,
            self.from_email or settings.DEFAULT_FROM_EMAIL,
            recipients,
            reply_to=reply_to or None,
            headers=self.headers or None,
        )
        if self.html:
            message.attach_alternative(inline_css(self.html), "text/html")
        for attachment in self.attachments.all():
            message.attach(attachment.mime_part())
        return message

    def send(self):
        """Blocking send; returns the number of messages the backend accepted."""
        return self.build_message().send()


class Attachment(models.Model):
    """A file attached to an Email, stored in the database so the worker needs no shared media."""

    email = models.ForeignKey(Email, verbose_name=_("email"), related_name="attachments", on_delete=models.CASCADE)
    filename = models.CharField(_("file name"), max_length=200)
    content = models.BinaryField(_("content"))
    content_type = models.CharField(_("content type"), max_length=100, help_text=_('For example "text/calendar".'))
    params = models.JSONField(
        _("content type parameters"),
        default=dict,
        blank=True,
        help_text=_('Extra Content-Type parameters, such as {"method": "REQUEST"} for a calendar invitation.'),
    )
    inline = models.BooleanField(
        _("inline"),
        default=False,
        help_text=_("Send without a Content-Disposition, as mail clients expect for calendar invitations."),
    )

    class Meta:
        verbose_name = _("attachment")
        verbose_name_plural = _("attachments")

    def __str__(self):
        return self.filename

    def mime_part(self):
        maintype, subtype = self.content_type.split("/", 1)
        part = MIMEPart()
        # Bytes in base64 keep the content exactly as stored; a str would have its CRLF line
        # endings rewritten, and iCalendar requires CRLF.
        options = {"maintype": maintype, "subtype": subtype, "cte": "base64", "params": {**self.params}}
        if maintype == "text":
            options["params"].setdefault("charset", "utf-8")
        if self.inline:
            options["params"]["name"] = self.filename
        else:
            options.update(disposition="attachment", filename=self.filename)
        part.set_content(bytes(self.content), **options)
        return part

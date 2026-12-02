import logging
from datetime import UTC, timedelta
from email.utils import parseaddr
from urllib.parse import urljoin

import requests
from django.conf import settings
from django.db import transaction
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.urls import reverse
from django.utils import formats, timezone
from django.utils.text import slugify
from django.utils.translation import gettext as _

from mail_queue.mails import MailAttachment, mail_context, queue_mail, queue_rendered_mail

from .models import Gathering, NotificationEvent
from .validators import is_valid_discord_webhook

logger = logging.getLogger(__name__)

DISCORD_AVATAR_PATH = "img/favicon.png"
DISCORD_USERNAME_MAX_LENGTH = 80
DISCORD_COLOR_CANCELLED = 0xA03A2D
DISCORD_COLOR_CONFIRMED = 0x263F2F
DISCORD_COLOR_DEFAULT = 0xC99B3F
DISCORD_FIELD_MAX_LENGTH = 1024

ONE_SHOT_EVENTS = {
    NotificationEvent.Event.CONFIRMED,
    NotificationEvent.Event.CANCELLED,
    NotificationEvent.Event.DEADLINE_APPROACHING,
    NotificationEvent.Event.GATHERING_REMINDER,
}

# Events whose participant email should carry an iTIP METHOD:REQUEST calendar
# invitation so mail clients offer to save the date directly.
CALENDAR_INVITE_EVENTS = {
    NotificationEvent.Event.CONFIRMED,
    NotificationEvent.Event.GATHERING_REMINDER,
}

ICAL_EVENT_STATUS = {
    Gathering.Status.CONFIRMED: "CONFIRMED",
    Gathering.Status.CANCELLED: "CANCELLED",
}


def _escape_ical(value):
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n").replace("\r", "")


def _ical_param(value):
    return value.replace("\r", " ").replace("\n", " ").replace('"', "'")


def _fold_ical_line(line, limit=75):
    """Fold a content line to 75 octets as required by RFC 5545 section 3.1."""
    if len(line.encode("utf-8")) <= limit:
        return line
    folded = []
    current = ""
    current_length = 0
    for char in line:
        char_length = len(char.encode("utf-8"))
        if current_length + char_length > limit:
            folded.append(current)
            current = " "
            current_length = 1
        current += char
        current_length += char_length
    folded.append(current)
    return "\r\n".join(folded)


def build_gathering_ical(gathering, absolute_url, *, method=None, attendees=(), organizer_email="", sequence=0):
    """Render the gathering as an RFC 5545 iCalendar object.

    Passing an iTIP ``method`` ("REQUEST" or "CANCEL") turns the calendar into
    a message that mail clients (Outlook, Thunderbird, Gmail, Apple Mail)
    offer to save to or remove from the calendar. The UID matches the calendar
    download, so clients correlate invitations, updates, and cancellations.
    """

    def utc_timestamp(value):
        return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//QuestBoard//EN",
        "CALSCALE:GREGORIAN",
    ]
    if method:
        lines.append(f"METHOD:{method}")
    lines.extend(
        [
            "BEGIN:VEVENT",
            f"UID:gathering-{gathering.pk}@questboard",
            f"DTSTAMP:{utc_timestamp(timezone.now())}",
            f"SEQUENCE:{sequence}",
            f"STATUS:{ICAL_EVENT_STATUS.get(gathering.status, 'TENTATIVE')}",
            f"SUMMARY:{_escape_ical(gathering.session_name)}",
            f"DESCRIPTION:{_escape_ical(f'{gathering.game_system} with {gathering.gm_name} - {absolute_url}')}",
        ]
    )
    if gathering.created_at:
        lines.append(f"CREATED:{utc_timestamp(gathering.created_at)}")
    if gathering.updated_at:
        lines.append(f"LAST-MODIFIED:{utc_timestamp(gathering.updated_at)}")
    if gathering.location:
        lines.append(f"LOCATION:{_escape_ical(gathering.location)}")
    if gathering.gathering_time:
        starts_at = gathering.starts_at.astimezone(UTC)
        lines.extend(
            [
                f"DTSTART:{starts_at:%Y%m%dT%H%M%SZ}",
                f"DTEND:{starts_at + timedelta(hours=4):%Y%m%dT%H%M%SZ}",
            ]
        )
    else:
        lines.extend(
            [
                f"DTSTART;VALUE=DATE:{gathering.gathering_day:%Y%m%d}",
                f"DTEND;VALUE=DATE:{gathering.gathering_day + timedelta(days=1):%Y%m%d}",
            ]
        )
    if method:
        lines.append(f'ORGANIZER;CN="{_ical_param(gathering.gm_name)}":mailto:{organizer_email}')
        for email, nickname in attendees:
            lines.append(f'ATTENDEE;CN="{_ical_param(nickname)}";PARTSTAT=ACCEPTED;RSVP=FALSE:mailto:{email}')
    lines.extend(["END:VEVENT", "END:VCALENDAR"])
    return "\r\n".join(_fold_ical_line(line) for line in lines) + "\r\n"


def discord_webhook_for(gathering):
    """The webhook a gathering posts to: its own, else its Fellowship's.

    The Fellowship webhook is resolved here at send time and never copied into the gathering, because
    anyone holding the gathering's admin link can read the gathering's own webhook.
    """
    if gathering.discord_webhook:
        return gathering.discord_webhook
    if gathering.fellowship_id:
        return gathering.fellowship.discord_webhook
    return ""


def format_suggestion(suggestion):
    """ "Fri, 12/12/2026 19:00": weekday, short date and the optional time in the active locale."""
    label = f"{formats.date_format(suggestion.date, 'D')}, {formats.date_format(suggestion.date, 'SHORT_DATE_FORMAT')}"
    if suggestion.time:
        label = f"{label} {formats.time_format(suggestion.time, 'TIME_FORMAT')}"
    return label


class NotificationService:
    def notify_admins_gathering_created(self, gathering, request):
        self._mail_admins(
            subject=f"QuestBoard gathering created: {gathering.session_name}",
            message=self._admin_gathering_message(
                gathering,
                request,
                heading="A gathering was created.",
            ),
        )

    def notify_admins_image_uploaded(self, gathering, request):
        image_url = request.build_absolute_uri(gathering.image.url) if gathering.image else ""
        message = self._admin_gathering_message(
            gathering,
            request,
            heading="A gathering image was uploaded.",
        )
        if image_url:
            message = f"{message}\nImage: {image_url}\n"
        self._mail_admins(
            subject=f"QuestBoard gathering image uploaded: {gathering.session_name}",
            message=message,
        )

    def notify(self, gathering, event, request=None, participation=None):
        if event in ONE_SHOT_EVENTS:
            with transaction.atomic():
                Gathering.objects.select_for_update().get(pk=gathering.pk)
                if NotificationEvent.objects.filter(gathering=gathering, event=event).exists():
                    return False
                NotificationEvent.objects.create(
                    gathering=gathering,
                    event=event,
                    payload={"participation_id": participation.pk if participation else None},
                )
        else:
            NotificationEvent.objects.create(
                gathering=gathering,
                event=event,
                payload={"participation_id": participation.pk if participation else None},
            )
        self._notify_participants(gathering, event)
        self._notify_discord(gathering, event, request=request, participation=participation)
        self._record_fellowship_activity(gathering, event, participation=participation)
        return True

    def _record_fellowship_activity(self, gathering, event, participation=None):
        if not gathering.fellowship_id:
            return
        from fellowships.models import FellowshipActivity

        activity_event = {
            NotificationEvent.Event.PARTICIPANT_JOINED: FellowshipActivity.Event.PARTICIPANT_JOINED,
            NotificationEvent.Event.PARTICIPANT_LEFT: FellowshipActivity.Event.PARTICIPANT_LEFT,
            NotificationEvent.Event.CONFIRMED: FellowshipActivity.Event.GATHERING_CONFIRMED,
            NotificationEvent.Event.CANCELLED: FellowshipActivity.Event.GATHERING_CANCELLED,
        }.get(event)
        if not activity_event:
            return
        if participation and participation.user_id:
            from fellowships.models import FellowshipMembership

            if not FellowshipMembership.objects.filter(
                fellowship=gathering.fellowship,
                user_id=participation.user_id,
            ).exists():
                return
        elif participation:
            return
        gathering.fellowship.record_activity(
            activity_event,
            actor=participation.user if participation and participation.user_id else None,
            gathering=gathering,
            payload={"nickname": participation.nickname} if participation else {},
        )

    def announce_public_link(self, gathering, request):
        webhook = discord_webhook_for(gathering)
        if not webhook:
            return
        public_url = request.build_absolute_uri(gathering.public_url())
        if gathering.is_scheduling:
            title = _("New date poll")
            description = _(
                "%(gm_name)s is looking for a date for %(session_name)s. Vote for the dates you can make."
            ) % {
                "gm_name": gathering.gm_name,
                "session_name": gathering.session_name,
            }
        else:
            title = _("New QuestBoard gathering")
            description = _("%(gm_name)s has created a gathering for %(session_name)s.") % {
                "gm_name": gathering.gm_name,
                "session_name": gathering.session_name,
            }
        self._post_discord(
            webhook,
            embed=self._discord_embed(
                gathering,
                title=title,
                description=description,
                public_url=public_url,
                request=request,
            ),
            gathering=gathering,
            request=request,
        )

    def _notify_participants(self, gathering, event):
        subject = _("QuestBoard: %(event)s - %(session_name)s") % {
            "event": self._notification_title(event),
            "session_name": gathering.session_name,
        }
        public_url = self._absolute_url(gathering.public_url())
        calendar_method = self._calendar_method(gathering, event)
        context = {
            "gathering": gathering,
            "event": event,
            "public_url": public_url,
            "calendar_method": calendar_method,
        }
        headers = {}
        if calendar_method:
            headers["Content-class"] = "urn:content-classes:calendarmessage"
        for participation in gathering.participations.select_related("user"):
            if not participation.wants_email:
                continue
            attachments = []
            if calendar_method:
                attachments.append(self._calendar_attachment(gathering, public_url, calendar_method, participation))
            queue_mail(
                "gathering_notification",
                participation.email,
                context=context,
                subject=subject,
                recipient=participation.user,
                headers=headers,
                attachments=attachments,
            )

    def _calendar_method(self, gathering, event):
        if not gathering.is_fixed_date:
            return None
        if event == NotificationEvent.Event.CANCELLED:
            return "CANCEL"
        if event in CALENDAR_INVITE_EVENTS and gathering.status == Gathering.Status.CONFIRMED:
            return "REQUEST"
        return None

    def _calendar_attachment(self, gathering, public_url, method, participation):
        organizer_email = parseaddr(settings.DEFAULT_FROM_EMAIL)[1] or settings.DEFAULT_FROM_EMAIL
        ical = build_gathering_ical(
            gathering,
            public_url,
            method=method,
            attendees=[(participation.email, participation.nickname)],
            organizer_email=organizer_email,
            sequence=1 if method == "CANCEL" else 0,
        )
        # An iTIP part: text/calendar with method=REQUEST/CANCEL and no Content-Disposition,
        # so mail clients offer to add or remove the event instead of listing a file.
        return MailAttachment(
            filename=f"{slugify(gathering.session_name) or 'questboard'}.ics",
            content=ical,
            content_type="text/calendar",
            params={"method": method},
            inline=True,
        )

    def _notification_title(self, event):
        titles = {
            NotificationEvent.Event.PARTICIPANT_JOINED: _("Participant joined"),
            NotificationEvent.Event.PARTICIPANT_LEFT: _("Participant left"),
            NotificationEvent.Event.CONFIRMED: _("Gathering confirmed"),
            NotificationEvent.Event.CANCELLED: _("Gathering cancelled"),
            NotificationEvent.Event.DEADLINE_APPROACHING: _("Registration closes soon"),
            NotificationEvent.Event.GATHERING_REMINDER: _("Gathering reminder"),
        }
        return titles[event]

    def _mail_admins(self, subject, message):
        """Alert every ADMINS address through the mail queue, like mail_admins() would.

        Going through the queue applies the DEBUG_EMAIL redirect and the retention purge.
        """
        addresses = [admin[1] if isinstance(admin, (list, tuple)) else admin for admin in settings.ADMINS]
        if not addresses:
            return
        subject = f"{settings.EMAIL_SUBJECT_PREFIX}{subject}"
        html = render_to_string(
            "mail_queue/html/admin_notification.html",
            {**mail_context(), "subject": subject, "message": message},
        )
        for address in addresses:
            queue_rendered_mail(address, subject, message, html, from_email=settings.SERVER_EMAIL)

    def _admin_gathering_message(self, gathering, request, heading):
        public_url = request.build_absolute_uri(gathering.public_url())
        admin_url = request.build_absolute_uri(gathering.admin_url())
        creator = gathering.creator.get_username() if gathering.creator else "Anonymous"
        return "\n".join(
            [
                heading,
                "",
                f"Session: {gathering.session_name}",
                f"Game system: {gathering.game_system}",
                f"Game master: {gathering.gm_name}",
                f"Creator: {creator}",
                f"Status: {gathering.get_status_display()}",
                f"When: {self._format_gathering_when(gathering)}",
                f"Public URL: {public_url}",
                f"Admin URL: {admin_url}",
            ]
        )

    def _notify_discord(self, gathering, event, request=None, participation=None):
        webhook = discord_webhook_for(gathering)
        if not gathering.post_to_discord or not webhook:
            return
        if not self._should_notify_discord(gathering, event):
            return
        public_url = self._absolute_url(
            reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}),
            request=request,
        )
        if event == NotificationEvent.Event.PARTICIPANT_JOINED:
            message = _("%(nickname)s joined %(session_name)s, a gathering by %(gm_name)s.") % {
                "nickname": participation.nickname,
                "session_name": gathering.session_name,
                "gm_name": gathering.gm_name,
            }
        elif event == NotificationEvent.Event.PARTICIPANT_LEFT:
            message = _("%(nickname)s left %(session_name)s, a gathering by %(gm_name)s.") % {
                "nickname": participation.nickname,
                "session_name": gathering.session_name,
                "gm_name": gathering.gm_name,
            }
        elif event == NotificationEvent.Event.CONFIRMED:
            message = _("%(session_name)s, a gathering by %(gm_name)s, is confirmed.") % {
                "session_name": gathering.session_name,
                "gm_name": gathering.gm_name,
            }
        elif event == NotificationEvent.Event.CANCELLED:
            message = _("%(session_name)s, a gathering by %(gm_name)s, is cancelled.") % {
                "session_name": gathering.session_name,
                "gm_name": gathering.gm_name,
            }
        elif event == NotificationEvent.Event.DEADLINE_APPROACHING:
            message = _("Registration closes soon for %(session_name)s, a gathering by %(gm_name)s.") % {
                "session_name": gathering.session_name,
                "gm_name": gathering.gm_name,
            }
        else:
            message = _("Reminder: %(session_name)s, a gathering by %(gm_name)s, is coming up.") % {
                "session_name": gathering.session_name,
                "gm_name": gathering.gm_name,
            }
        self._post_discord(
            webhook,
            embed=self._discord_embed(
                gathering,
                title=self._notification_title(event),
                description=message,
                public_url=public_url,
                request=request,
                event=event,
            ),
            gathering=gathering,
            request=request,
        )

    def _should_notify_discord(self, gathering, event):
        settings_by_event = {
            NotificationEvent.Event.PARTICIPANT_JOINED: gathering.discord_notify_participant_joined,
            NotificationEvent.Event.PARTICIPANT_LEFT: gathering.discord_notify_participant_left,
            NotificationEvent.Event.DEADLINE_APPROACHING: gathering.discord_notify_deadline,
            NotificationEvent.Event.GATHERING_REMINDER: gathering.discord_notify_gathering,
        }
        return settings_by_event.get(event, True)

    def _post_discord(self, webhook, content="", gathering=None, request=None, embed=None):
        payload = {}
        if content:
            payload["content"] = content
        if embed:
            payload["embeds"] = [embed]
        if gathering:
            payload["username"] = self._discord_username(gathering)
            avatar_url = self._discord_avatar_url(request=request)
            if avatar_url:
                payload["avatar_url"] = avatar_url
        # Rows stored before the field was validated may still hold a
        # non-Discord URL, so re-check here rather than trusting the database.
        if not is_valid_discord_webhook(webhook):
            logger.warning("Refusing to post to a non-Discord webhook URL")
            return
        try:
            response = requests.post(webhook, json=payload, timeout=5, allow_redirects=False)
            response.raise_for_status()
        except requests.RequestException:
            logger.exception("Discord webhook notification failed")

    def _discord_username(self, gathering):
        username = f"QuestBoard - {gathering.session_name}"
        return username[:DISCORD_USERNAME_MAX_LENGTH]

    def _discord_avatar_url(self, request=None):
        return self._absolute_url(static(DISCORD_AVATAR_PATH), request=request)

    def _discord_gathering_image_url(self, gathering, request=None):
        if not gathering.image:
            return ""
        return self._absolute_url(gathering.image.url, request=request)

    def _discord_embed(self, gathering, title, description, public_url, request=None, event=None):
        avatar_url = self._discord_avatar_url(request=request)
        image_url = self._discord_gathering_image_url(gathering, request=request)
        local_deadline = (
            timezone.localtime(gathering.registration_deadline) if gathering.registration_deadline else None
        )
        fields = [
            {"name": _("Session"), "value": gathering.session_name, "inline": True},
            {"name": _("Game system"), "value": gathering.game_system, "inline": True},
            {"name": _("Game master"), "value": gathering.gm_name, "inline": True},
        ]
        if gathering.fellowship_id:
            fields.append({"name": _("Fellowship"), "value": gathering.fellowship.name, "inline": True})
        if gathering.is_scheduling:
            fields.extend(
                [
                    {"name": _("Suggested dates"), "value": self._discord_suggestion_list(gathering), "inline": False},
                    {"name": _("Vote now"), "value": public_url, "inline": False},
                ]
            )
        else:
            fields.extend(
                [
                    {"name": _("When"), "value": self._format_gathering_when(gathering), "inline": True},
                    {
                        "name": _("Registration deadline"),
                        "value": local_deadline.strftime("%Y-%m-%d %H:%M") if local_deadline else _("No deadline"),
                        "inline": True,
                    },
                    {"name": _("Status"), "value": gathering.get_status_display(), "inline": True},
                    {"name": _("Join the gathering"), "value": public_url, "inline": False},
                ]
            )
        embed = {
            "title": title,
            "url": public_url,
            "description": description,
            "color": self._discord_embed_color(event),
            "fields": fields,
            "footer": {"text": _("QuestBoard")},
        }
        if avatar_url:
            embed["thumbnail"] = {"url": avatar_url}
            embed["footer"]["icon_url"] = avatar_url
        if image_url:
            embed["image"] = {"url": image_url}
        return embed

    def _discord_suggestion_list(self, gathering):
        """One line per suggested date, cut to the length Discord accepts for a field value."""
        lines = [format_suggestion(suggestion) for suggestion in gathering.date_suggestions.all()]
        if not lines:
            return _("No dates yet")
        value = ""
        for index, line in enumerate(lines):
            more = "\n" + _("and %(count)s more") % {"count": len(lines) - index}
            candidate = f"{value}\n{line}" if value else line
            if len(candidate) + len(more) > DISCORD_FIELD_MAX_LENGTH and index < len(lines) - 1:
                return value + more
            value = candidate
        return value[:DISCORD_FIELD_MAX_LENGTH]

    def notify_fellowship_poll_created(self, gathering, request):
        """Mail every Fellowship member who wants email about a new date poll, except its creator."""
        if not gathering.fellowship_id:
            return 0
        from fellowships.models import FellowshipMembership

        recipients = (
            FellowshipMembership.objects.filter(
                fellowship_id=gathering.fellowship_id,
                user__notify_by_email=True,
                user__is_active=True,
                user__email__gt="",
            )
            .exclude(user_id=gathering.creator_id)
            .select_related("user")
        )
        recipients = [membership.user for membership in recipients]
        context = {
            "gathering": gathering,
            "fellowship": gathering.fellowship,
            "suggestions": [format_suggestion(suggestion) for suggestion in gathering.date_suggestions.all()],
            "public_url": request.build_absolute_uri(gathering.public_url()),
        }
        for member in recipients:
            queue_mail("poll_created", member.email, context=context, recipient=member, user=gathering.creator)
        return len(recipients)

    def _format_gathering_when(self, gathering):
        if gathering.is_scheduling:
            return _("Date poll")
        if not gathering.gathering_day:
            return _("No date set")
        if gathering.gathering_time:
            starts_at = timezone.localtime(gathering.starts_at)
            return formats.date_format(starts_at, "SHORT_DATETIME_FORMAT")
        return formats.date_format(gathering.gathering_day, "DATE_FORMAT")

    def _discord_embed_color(self, event=None):
        if event == NotificationEvent.Event.CONFIRMED:
            return DISCORD_COLOR_CONFIRMED
        if event == NotificationEvent.Event.CANCELLED:
            return DISCORD_COLOR_CANCELLED
        return DISCORD_COLOR_DEFAULT

    def _absolute_url(self, path, request=None):
        if request:
            location = path if path.startswith("/") else f"/{path}"
            return request.build_absolute_uri(location)
        if settings.SITE_URL:
            return urljoin(f"{settings.SITE_URL}/", path.lstrip("/"))
        return path if path.startswith(("http://", "https://")) else ""


notification_service = NotificationService()

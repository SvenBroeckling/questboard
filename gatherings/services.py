import logging
from urllib.parse import urljoin

import requests
from django.conf import settings
from django.core.mail import mail_admins, send_mail
from django.utils import formats
from django.templatetags.static import static
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import Gathering, NotificationEvent

logger = logging.getLogger(__name__)

DISCORD_AVATAR_PATH = "img/favicon.png"
DISCORD_USERNAME_MAX_LENGTH = 80
DISCORD_COLOR_CANCELLED = 0xA03A2D
DISCORD_COLOR_CONFIRMED = 0x263F2F
DISCORD_COLOR_DEFAULT = 0xC99B3F


class NotificationService:
    def notify_admins_gathering_created(self, gathering, request):
        self._mail_admins(
            subject=f"QuestBoard gathering created: {gathering.campaign}",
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
            subject=f"QuestBoard gathering image uploaded: {gathering.campaign}",
            message=message,
        )

    def notify(self, gathering, event, request=None, participation=None):
        NotificationEvent.objects.create(
            gathering=gathering,
            event=event,
            payload={"participation_id": participation.pk if participation else None},
        )
        self._notify_participants(gathering, event)
        self._notify_discord(gathering, event, request=request, participation=participation)

    def announce_public_link(self, gathering, request):
        if not gathering.discord_webhook:
            return
        public_url = request.build_absolute_uri(gathering.public_url())
        self._post_discord(
            gathering.discord_webhook,
            embed=self._discord_embed(
                gathering,
                title=_("New QuestBoard gathering"),
                description=_("%(gm_name)s has created a gathering for %(campaign)s.")
                % {"gm_name": gathering.gm_name, "campaign": gathering.campaign},
                public_url=public_url,
                request=request,
            ),
            gathering=gathering,
            request=request,
        )

    def _notify_participants(self, gathering, event):
        subject = _("QuestBoard: %(status)s - %(campaign)s by %(gm_name)s") % {
            "status": gathering.get_status_display(),
            "campaign": gathering.campaign,
            "gm_name": gathering.gm_name,
        }
        message = render_to_string(
            "gatherings/email/notification.txt",
            {"gathering": gathering, "event": event},
        )
        recipients = [p.email for p in gathering.participations.all() if p.wants_email]
        if recipients:
            send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, recipients, fail_silently=True)

    def _mail_admins(self, subject, message):
        if not settings.ADMINS:
            return
        mail_admins(subject, message, fail_silently=True)

    def _admin_gathering_message(self, gathering, request, heading):
        public_url = request.build_absolute_uri(gathering.public_url())
        admin_url = request.build_absolute_uri(gathering.admin_url())
        creator = gathering.creator.get_username() if gathering.creator else "Anonymous"
        return "\n".join(
            [
                heading,
                "",
                f"Campaign: {gathering.campaign}",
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
        if not gathering.post_to_discord or not gathering.discord_webhook:
            return
        if not self._should_notify_discord(gathering, event):
            return
        public_url = self._absolute_url(
            reverse("gatherings:participate", kwargs={"public_hash": gathering.public_hash}),
            request=request,
        )
        messages = {
            NotificationEvent.Event.PARTICIPANT_JOINED: _(
                "%(nickname)s joined %(campaign)s, a gathering by %(gm_name)s."
            )
            % {"nickname": participation.nickname, "campaign": gathering.campaign, "gm_name": gathering.gm_name},
            NotificationEvent.Event.PARTICIPANT_LEFT: _("%(nickname)s left %(campaign)s, a gathering by %(gm_name)s.")
            % {"nickname": participation.nickname, "campaign": gathering.campaign, "gm_name": gathering.gm_name},
            NotificationEvent.Event.CONFIRMED: _("%(campaign)s, a gathering by %(gm_name)s, is confirmed.")
            % {"campaign": gathering.campaign, "gm_name": gathering.gm_name},
            NotificationEvent.Event.CANCELLED: _("%(campaign)s, a gathering by %(gm_name)s, is cancelled.")
            % {"campaign": gathering.campaign, "gm_name": gathering.gm_name},
            NotificationEvent.Event.DEADLINE_APPROACHING: _(
                "Registration closes soon for %(campaign)s, a gathering by %(gm_name)s."
            )
            % {"campaign": gathering.campaign, "gm_name": gathering.gm_name},
            NotificationEvent.Event.GATHERING_REMINDER: _(
                "Reminder: %(campaign)s, a gathering by %(gm_name)s, is coming up."
            )
            % {"campaign": gathering.campaign, "gm_name": gathering.gm_name},
        }
        titles = {
            NotificationEvent.Event.PARTICIPANT_JOINED: _("Participant joined"),
            NotificationEvent.Event.PARTICIPANT_LEFT: _("Participant left"),
            NotificationEvent.Event.CONFIRMED: _("Gathering confirmed"),
            NotificationEvent.Event.CANCELLED: _("Gathering cancelled"),
            NotificationEvent.Event.DEADLINE_APPROACHING: _("Registration closes soon"),
            NotificationEvent.Event.GATHERING_REMINDER: _("Gathering reminder"),
        }
        self._post_discord(
            gathering.discord_webhook,
            embed=self._discord_embed(
                gathering,
                title=titles[event],
                description=messages[event],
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
        try:
            response = requests.post(webhook, json=payload, timeout=5)
            response.raise_for_status()
        except requests.RequestException:
            logger.exception("Discord webhook notification failed")

    def _discord_username(self, gathering):
        username = f"QuestBoard - {gathering.campaign}"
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
        local_deadline = timezone.localtime(gathering.registration_deadline) if gathering.registration_deadline else None
        embed = {
            "title": title,
            "url": public_url,
            "description": description,
            "color": self._discord_embed_color(event),
            "fields": [
                {"name": _("Campaign"), "value": gathering.campaign, "inline": True},
                {"name": _("Game system"), "value": gathering.game_system, "inline": True},
                {"name": _("Game master"), "value": gathering.gm_name, "inline": True},
                {"name": _("When"), "value": self._format_gathering_when(gathering), "inline": True},
                {
                    "name": _("Registration deadline"),
                    "value": local_deadline.strftime("%Y-%m-%d %H:%M") if local_deadline else _("No deadline"),
                    "inline": True,
                },
                {"name": _("Status"), "value": gathering.get_status_display(), "inline": True},
                {"name": _("Join the gathering"), "value": public_url, "inline": False},
            ],
            "footer": {"text": _("QuestBoard")},
        }
        if avatar_url:
            embed["thumbnail"] = {"url": avatar_url}
            embed["footer"]["icon_url"] = avatar_url
        if image_url:
            embed["image"] = {"url": image_url}
        return embed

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

import logging

import requests
from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.translation import gettext as _

from .models import Gathering, NotificationEvent

logger = logging.getLogger(__name__)


class NotificationService:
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
        self._post_discord(
            gathering.discord_webhook,
            _("New QuestBoard poll for %(campaign)s: %(url)s")
            % {"campaign": gathering.campaign, "url": request.build_absolute_uri(gathering.public_url())},
        )

    def _notify_participants(self, gathering, event):
        subject = _("QuestBoard: %(status)s - %(campaign)s") % {
            "status": gathering.get_status_display(),
            "campaign": gathering.campaign,
        }
        message = render_to_string(
            "gatherings/email/notification.txt",
            {"gathering": gathering, "event": event},
        )
        recipients = [p.email for p in gathering.participations.all() if p.wants_email]
        if recipients:
            send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, recipients, fail_silently=True)

    def _notify_discord(self, gathering, event, request=None, participation=None):
        if not gathering.discord_webhook:
            return
        public_url = request.build_absolute_uri(gathering.public_url()) if request else reverse(
            "gatherings:participate", kwargs={"public_hash": gathering.public_hash}
        )
        messages = {
            NotificationEvent.Event.PARTICIPANT_JOINED: _("%(nickname)s joined %(campaign)s.")
            % {"nickname": participation.nickname, "campaign": gathering.campaign},
            NotificationEvent.Event.CONFIRMED: _("%(campaign)s is confirmed.") % {"campaign": gathering.campaign},
            NotificationEvent.Event.CANCELLED: _("%(campaign)s is cancelled.") % {"campaign": gathering.campaign},
            NotificationEvent.Event.DEADLINE_APPROACHING: _("Registration closes soon for %(campaign)s.")
            % {"campaign": gathering.campaign},
            NotificationEvent.Event.GATHERING_REMINDER: _("Reminder: %(campaign)s is coming up.")
            % {"campaign": gathering.campaign},
        }
        self._post_discord(gathering.discord_webhook, f"{messages[event]}\n{public_url}")

    def _post_discord(self, webhook, content):
        try:
            response = requests.post(webhook, json={"content": content}, timeout=5)
            response.raise_for_status()
        except requests.RequestException:
            logger.exception("Discord webhook notification failed")


notification_service = NotificationService()

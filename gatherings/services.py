import logging

import requests
from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse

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
            f"New QuestBoard poll for {gathering.campaign}: {request.build_absolute_uri(gathering.public_url())}",
        )

    def _notify_participants(self, gathering, event):
        subject = f"QuestBoard: {gathering.get_status_display()} - {gathering.campaign}"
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
            NotificationEvent.Event.PARTICIPANT_JOINED: f"{participation.nickname} joined {gathering.campaign}.",
            NotificationEvent.Event.CONFIRMED: f"{gathering.campaign} is confirmed.",
            NotificationEvent.Event.CANCELLED: f"{gathering.campaign} is cancelled.",
            NotificationEvent.Event.DEADLINE_APPROACHING: f"Registration closes soon for {gathering.campaign}.",
            NotificationEvent.Event.GATHERING_REMINDER: f"Reminder: {gathering.campaign} is coming up.",
        }
        self._post_discord(gathering.discord_webhook, f"{messages[event]}\n{public_url}")

    def _post_discord(self, webhook, content):
        try:
            response = requests.post(webhook, json={"content": content}, timeout=5)
            response.raise_for_status()
        except requests.RequestException:
            logger.exception("Discord webhook notification failed")


notification_service = NotificationService()

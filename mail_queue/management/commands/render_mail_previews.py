"""Render every mail (subject, text, HTML) with sample data into a folder, for a visual check.

    uv run python manage.py render_mail_previews /tmp/mails --language de

The HTML goes through the same CSS inlining as a sent mail. Nothing is stored or sent.
"""

import datetime as dt
from pathlib import Path
from types import SimpleNamespace

from django.core.management.base import BaseCommand
from django.template.loader import render_to_string
from django.utils import timezone, translation

from fellowships.models import Fellowship
from gatherings.models import Gathering
from mail_queue.mails import mail_context, render_mail
from mail_queue.models import inline_css
from profiles.models import RPGSystemSuggestion, User


def sample_mails():
    """(file name, mail name, extra context, mail_context user) for every mail and variant."""
    mara = User(username="mara", name="Mara", email="mara@example.com")
    jonas = User(username="jonas", name="Jonas", email="jonas@example.com")
    fellowship = Fellowship(name="Die Grauen Wanderer", slug="die-grauen-wanderer")
    base_url = "https://questboard.example"
    public_url = f"{base_url}/gatherings/join/uv69LPg9O7ttk9s-J3KV_AuZz6Sr/"
    fixed = Gathering(
        session_name="Die Phileasson-Saga, Teil 3",
        game_system="Das Schwarze Auge 5",
        gm_name="Mara",
        location="Discord + Foundry",
        status=Gathering.Status.CONFIRMED,
        gathering_day=timezone.localdate() + dt.timedelta(days=6),
        gathering_time=dt.time(19, 0),
    )
    poll = Gathering(
        session_name="One-shot: Dead Planet",
        game_system="Mothership",
        gm_name="Mara",
        status=Gathering.Status.SCHEDULING,
    )
    suggestion = RPGSystemSuggestion(
        suggested_name="Mausritter",
        submitted_by=jonas,
        reference_url="https://mausritter.com",
        notes="Kleine Mäuse, große Abenteuer. Läuft bei uns am Mittwoch.",
    )
    gathering_context = {"public_url": public_url, "calendar_method": None}
    return [
        (
            "activation",
            "activation",
            {
                "scheme": "https",
                "site": SimpleNamespace(domain="questboard.example"),
                "activation_key": "ImpvbmFzIg:1vQb7k:abc",
                "expiration_days": 7,
                "next_url": "/gatherings/join/uv69LPg9O7ttk9s/",
            },
            jonas,
        ),
        (
            "password_reset",
            "password_reset",
            {"protocol": "https", "domain": "questboard.example", "uid": "Mg", "token": "c4k2-0123456789abcdef"},
            jonas,
        ),
        (
            "email_change",
            "email_change",
            {
                "new_email": "jonas@neu.example",
                "confirmation_url": f"{base_url}/profile/email/confirm/abc/",
                "expiration_days": 3,
            },
            jonas,
        ),
        (
            "fellowship_invitation",
            "fellowship_invitation",
            {
                "fellowship": fellowship,
                "invitation_url": f"{base_url}/fellowships/invite/abc/",
                "expires_at": timezone.now() + dt.timedelta(days=14),
            },
            mara,
        ),
        (
            "fellowship_access_request",
            "fellowship_access_request",
            {"fellowship": fellowship, "requester": jonas, "management_url": f"{base_url}/fellowships/1/manage/"},
            jonas,
        ),
        (
            "poll_created",
            "poll_created",
            {
                "gathering": poll,
                "fellowship": fellowship,
                "suggestions": ["Do, 10.12.2026 19:30", "Sa, 12.12.2026 19:30", "Do, 17.12.2026 19:30"],
                "public_url": public_url,
            },
            mara,
        ),
        (
            "gathering_notification-confirmed",
            "gathering_notification",
            {**gathering_context, "gathering": fixed, "event": "confirmed", "calendar_method": "REQUEST"},
            jonas,
        ),
        (
            "gathering_notification-joined",
            "gathering_notification",
            {**gathering_context, "gathering": poll, "event": "participant_joined"},
            jonas,
        ),
        (
            "rpg_suggestion_staff",
            "rpg_suggestion_staff",
            {
                "suggestion": suggestion,
                "admin_change_url": f"{base_url}/admin/profiles/rpgsystemsuggestion/1/change/",
                "admin_list_url": f"{base_url}/admin/profiles/rpgsystemsuggestion/",
            },
            jonas,
        ),
    ]


class Command(BaseCommand):
    help = "Render every mail with sample data into a folder (subject, text and inlined HTML)."

    def add_arguments(self, parser):
        parser.add_argument("output", type=Path)
        parser.add_argument("--language", default="de")
        parser.add_argument(
            "--base-url",
            help="Override base_url and the image URLs, e.g. file:///path/to/checkout for offline previews.",
        )

    def handle(self, *args, output, language, base_url=None, **options):
        output.mkdir(parents=True, exist_ok=True)
        with translation.override(language):
            for file_name, name, extra, user in sample_mails():
                context = {**mail_context(user=user), **extra}
                if base_url:
                    context["base_url"] = base_url
                    context["logo_url"] = f"{base_url}/static/img/email/questboard-mark.png"
                subject = None
                if name in {"gathering_notification", "rpg_suggestion_staff"}:
                    subject = f"QuestBoard: {file_name}"
                subject, text, html = render_mail(name, context, subject)
                (output / f"{file_name}.txt").write_text(f"Subject: {subject}\n\n{text}")
                (output / f"{file_name}.html").write_text(inline_css(html))
                self.stdout.write(f"{file_name}: {subject}")
            # Admin alerts have only an HTML template (gatherings.services._mail_admins).
            context = {
                **mail_context(),
                "subject": "New QuestBoard gathering",
                "message": "New QuestBoard gathering\n\nSession: One-shot: Dead Planet\nGame system: Mothership",
            }
            if base_url:
                context["base_url"] = base_url
                context["logo_url"] = f"{base_url}/static/img/email/questboard-mark.png"
            html = render_to_string("mail_queue/html/admin_notification.html", context)
            (output / "admin_notification.html").write_text(inline_css(html))
            self.stdout.write("admin_notification: (HTML only)")

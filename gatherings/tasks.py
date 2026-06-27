from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from .models import Gathering, NotificationEvent
from .services import notification_service


@shared_task
def process_registration_deadlines():
    now = timezone.now()
    gatherings = Gathering.objects.filter(
        status=Gathering.Status.OPEN,
        registration_deadline__isnull=False,
        registration_deadline__lte=now,
    )
    for gathering in gatherings:
        if gathering.close_registration():
            event = (
                NotificationEvent.Event.CONFIRMED
                if gathering.status == Gathering.Status.CONFIRMED
                else NotificationEvent.Event.CANCELLED
            )
            notification_service.notify(gathering, event)


@shared_task
def send_due_reminders():
    now = timezone.now()
    deadline_window = now + timedelta(days=1)
    gathering_window = now + timedelta(days=2)
    deadline_due = Gathering.objects.filter(
        status=Gathering.Status.OPEN,
        deadline_reminder_sent_at__isnull=True,
        registration_deadline__isnull=False,
        registration_deadline__gt=now,
        registration_deadline__lte=deadline_window,
    )
    for gathering in deadline_due:
        notification_service.notify(gathering, NotificationEvent.Event.DEADLINE_APPROACHING)
        gathering.deadline_reminder_sent_at = now
        gathering.save(update_fields=["deadline_reminder_sent_at", "updated_at"])

    gathering_due = Gathering.objects.filter(
        status=Gathering.Status.CONFIRMED,
        gathering_reminder_sent_at__isnull=True,
        gathering_day__isnull=False,
        gathering_day__gte=now.date(),
        gathering_day__lte=gathering_window.date(),
    )
    for gathering in gathering_due:
        starts_at = gathering.starts_at
        if not starts_at or not (now < starts_at <= gathering_window):
            continue
        notification_service.notify(gathering, NotificationEvent.Event.GATHERING_REMINDER)
        gathering.gathering_reminder_sent_at = now
        gathering.save(update_fields=["gathering_reminder_sent_at", "updated_at"])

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
        status = Gathering.Status.CONFIRMED if gathering.has_met_minimum else Gathering.Status.CANCELLED
        claimed = Gathering.objects.filter(
            pk=gathering.pk,
            status=Gathering.Status.OPEN,
        ).update(status=status, updated_at=now)
        if not claimed:
            continue
        gathering.status = status
        event = (
            NotificationEvent.Event.CONFIRMED
            if status == Gathering.Status.CONFIRMED
            else NotificationEvent.Event.CANCELLED
        )
        notification_service.notify(gathering, event)


@shared_task
def send_due_reminders():
    now = timezone.now()
    deadline_window = now + timedelta(days=1)
    gathering_window = now + timedelta(days=2)
    deadline_due = list(
        Gathering.objects.filter(
            status=Gathering.Status.OPEN,
            deadline_reminder_sent_at__isnull=True,
            registration_deadline__isnull=False,
            registration_deadline__gt=now,
            registration_deadline__lte=deadline_window,
        )
    )
    for gathering in deadline_due:
        claimed = Gathering.objects.filter(
            pk=gathering.pk,
            deadline_reminder_sent_at__isnull=True,
        ).update(deadline_reminder_sent_at=now, updated_at=now)
        if not claimed:
            continue
        notification_service.notify(gathering, NotificationEvent.Event.DEADLINE_APPROACHING)

    gathering_due = list(
        Gathering.objects.filter(
            status=Gathering.Status.CONFIRMED,
            gathering_reminder_sent_at__isnull=True,
            gathering_day__isnull=False,
            gathering_day__gte=now.date(),
            gathering_day__lte=gathering_window.date(),
        )
    )
    for gathering in gathering_due:
        starts_at = gathering.starts_at
        if not starts_at or not (now < starts_at <= gathering_window):
            continue
        claimed = Gathering.objects.filter(
            pk=gathering.pk,
            gathering_reminder_sent_at__isnull=True,
        ).update(gathering_reminder_sent_at=now, updated_at=now)
        if not claimed:
            continue
        notification_service.notify(gathering, NotificationEvent.Event.GATHERING_REMINDER)

import secrets
from datetime import datetime, time

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .validators import validate_discord_webhook


def secure_hash():
    return secrets.token_urlsafe(32)


def combine_local(day, clock_time=None):
    """Combine a date and an optional time into an aware local datetime.

    A missing time means midnight, matching how an all-day gathering is stored.
    """
    combined = datetime.combine(day, clock_time or time.min)
    if timezone.is_naive(combined):
        combined = timezone.make_aware(combined, timezone.get_current_timezone())
    return combined


class Gathering(models.Model):
    class Status(models.TextChoices):
        SCHEDULING = "scheduling", _("Scheduling")
        OPEN = "open", _("Open")
        CONFIRMED = "confirmed", _("Confirmed")
        CANCELLED = "cancelled", _("Cancelled")

    public_hash = models.CharField(_("public hash"), max_length=96, unique=True, default=secure_hash, editable=False)
    admin_hash = models.CharField(_("admin hash"), max_length=96, unique=True, default=secure_hash, editable=False)
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("creator"),
        related_name="gatherings",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    fellowship = models.ForeignKey(
        "fellowships.Fellowship",
        verbose_name=_("fellowship"),
        related_name="gatherings",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    gm_name = models.CharField(_("Your name"), max_length=150, default="unknown")
    game_system = models.CharField(_("game system"), max_length=160)
    session_name = models.CharField(_("session name"), max_length=200)
    gathering_day = models.DateField(_("gathering date"), null=True, blank=True)
    gathering_time = models.TimeField(_("gathering time"), null=True, blank=True)
    registration_deadline = models.DateTimeField(_("registration deadline"), null=True, blank=True)
    minimum_players = models.PositiveSmallIntegerField(_("minimum players"), validators=[MinValueValidator(1)])
    maximum_players = models.PositiveSmallIntegerField(
        _("maximum players"),
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
    )
    location = models.CharField(_("location"), max_length=240, blank=True)
    image = models.ImageField(_("gathering image"), upload_to="gatherings/", blank=True)
    discord_webhook = models.URLField(_("Discord webhook"), blank=True, validators=[validate_discord_webhook])
    post_to_discord = models.BooleanField(_("post to Discord"), default=False)
    discord_notify_participant_joined = models.BooleanField(_("Notify when a participant enters"), default=True)
    discord_notify_participant_left = models.BooleanField(_("Notify when a participant leaves"), default=False)
    discord_notify_deadline = models.BooleanField(_("Notify before the deadline"), default=True)
    discord_notify_gathering = models.BooleanField(_("Notify when the event starts"), default=True)
    status = models.CharField(_("status"), max_length=24, choices=Status.choices, default=Status.OPEN)
    # The poll date a manager confirmed. The date itself can change later in the settings, so the
    # page cannot tell the confirmed suggestion from the others by comparing dates.
    confirmed_suggestion = models.ForeignKey(
        "SchedulingDateSuggestion",
        verbose_name=_("confirmed date suggestion"),
        related_name="+",
        null=True,
        blank=True,
        editable=False,
        on_delete=models.SET_NULL,
    )
    deadline_reminder_sent_at = models.DateTimeField(_("deadline reminder sent at"), null=True, blank=True)
    gathering_reminder_sent_at = models.DateTimeField(_("gathering reminder sent at"), null=True, blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        ordering = ["registration_deadline", "gathering_day", "gathering_time"]
        verbose_name = _("gathering")
        verbose_name_plural = _("gatherings")

    def __str__(self):
        return f"{self.session_name} ({self.game_system})"

    @property
    def has_met_minimum(self):
        return self.participations.count() >= self.minimum_players

    @property
    def has_reached_maximum(self):
        return self.maximum_players is not None and self.participations.count() >= self.maximum_players

    @property
    def is_scheduling(self):
        return self.status == self.Status.SCHEDULING

    @property
    def is_fixed_date(self):
        return bool(self.gathering_day)

    @property
    def starts_at(self):
        if not self.gathering_day:
            return None
        return combine_local(self.gathering_day, self.gathering_time)

    @property
    def gathering_date(self):
        return self.starts_at

    @gathering_date.setter
    def gathering_date(self, value):
        if value is None:
            self.gathering_day = None
            self.gathering_time = None
            return
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        self.gathering_day = value.date()
        self.gathering_time = value.time().replace(microsecond=0)

    def clean(self):
        if self.maximum_players is not None and self.maximum_players < self.minimum_players:
            raise ValidationError({"maximum_players": _("Maximum players must be at least the minimum players.")})

    def public_url(self):
        """The page of the gathering.

        A Fellowship gathering has one page inside its Fellowship. The public hash in that URL still
        lets someone who is not a member yet find the way in (join, access request, register).
        """
        if self.fellowship_id:
            return reverse(
                "fellowships:gathering", kwargs={"slug": self.fellowship.slug, "public_hash": self.public_hash}
            )
        return reverse("gatherings:participate", kwargs={"public_hash": self.public_hash})

    def admin_url(self):
        """Where the gathering is managed.

        Without a Fellowship the private admin link is the right to manage. A Fellowship gathering is
        managed on its page by the Fellowship admins and GMs; its admin link grants nothing.
        """
        if self.fellowship_id:
            return f"{self.public_url()}#manage"
        return reverse("gatherings:admin", kwargs={"admin_hash": self.admin_hash})

    def full_public_url(self, request):
        return request.build_absolute_uri(self.public_url())

    def full_admin_url(self, request):
        return request.build_absolute_uri(self.admin_url())

    def close_registration(self):
        if self.status != self.Status.OPEN:
            return False
        self.status = self.Status.CONFIRMED if self.has_met_minimum else self.Status.CANCELLED
        self.save(update_fields=["status", "updated_at"])
        return True

    def discard_scheduling_dates(self):
        """Remove the date poll and its votes before returning to a normal gathering."""
        self.date_suggestions.all().delete()

    @classmethod
    def remember_in_session(cls, request, gathering):
        claimable = request.session.setdefault("claimable_gathering_ids", [])
        if gathering.pk not in claimable:
            claimable.append(gathering.pk)
            request.session.modified = True

    @classmethod
    def claimable_for_session(cls, request):
        ids = request.session.get("claimable_gathering_ids", [])
        return cls.objects.filter(pk__in=ids, creator__isnull=True)

    @classmethod
    def claim_for_user(cls, request, user):
        gatherings = cls.claimable_for_session(request)
        count = gatherings.update(creator=user)
        request.session["claimable_gathering_ids"] = []
        request.session.modified = True
        return count


class SchedulingDateSuggestion(models.Model):
    gathering = models.ForeignKey(
        Gathering,
        verbose_name=_("gathering"),
        related_name="date_suggestions",
        on_delete=models.CASCADE,
    )
    date = models.DateField(_("date suggestion"))
    time = models.TimeField(_("time suggestion"), null=True, blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        ordering = ["date", "time", "created_at"]
        verbose_name = _("date suggestion")
        verbose_name_plural = _("date suggestions")
        constraints = [
            models.UniqueConstraint(
                fields=["gathering", "date", "time"],
                name="unique_suggestion_per_gathering",
            )
        ]

    def __str__(self):
        if self.time:
            return f"{self.date} {self.time:%H:%M}"
        return str(self.date)


class Participation(models.Model):
    gathering = models.ForeignKey(
        Gathering,
        verbose_name=_("gathering"),
        related_name="participations",
        on_delete=models.CASCADE,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("user"),
        related_name="participations",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    session_key = models.CharField(_("session key"), max_length=40, blank=True, db_index=True)
    nickname = models.CharField(_("nickname"), max_length=120)
    email = models.EmailField(_("email address"), blank=True)
    notifications_enabled = models.BooleanField(_("notifications enabled"), default=False)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        verbose_name = _("participation")
        verbose_name_plural = _("participations")
        constraints = [
            models.UniqueConstraint(
                fields=["gathering", "nickname"],
                name="unique_participant_nickname_per_gathering",
            ),
            models.UniqueConstraint(
                fields=["gathering", "user"],
                condition=Q(user__isnull=False),
                name="unique_participant_user_per_gathering",
            ),
            models.UniqueConstraint(
                fields=["gathering", "session_key"],
                condition=Q(session_key__gt=""),
                name="unique_participant_session_per_gathering",
            ),
        ]

    def __str__(self):
        return f"{self.nickname} for {self.gathering}"

    def clean(self):
        if self.notifications_enabled and not self.email:
            raise ValidationError({"email": _("Email is required when notifications are enabled.")})

    @property
    def wants_email(self):
        return self.notifications_enabled and bool(self.email)


class SchedulingDateSelection(models.Model):
    participation = models.ForeignKey(
        Participation,
        verbose_name=_("participation"),
        related_name="date_selections",
        on_delete=models.CASCADE,
    )
    suggestion = models.ForeignKey(
        SchedulingDateSuggestion,
        verbose_name=_("date suggestion"),
        related_name="selections",
        on_delete=models.CASCADE,
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        verbose_name = _("date selection")
        verbose_name_plural = _("date selections")
        constraints = [
            models.UniqueConstraint(
                fields=["participation", "suggestion"],
                name="unique_scheduling_selection",
            )
        ]

    def __str__(self):
        return f"{self.participation} -> {self.suggestion}"


class NotificationEvent(models.Model):
    class Event(models.TextChoices):
        PARTICIPANT_JOINED = "participant_joined", _("New participant joined")
        PARTICIPANT_LEFT = "participant_left", _("Participant left")
        CONFIRMED = "confirmed", _("Gathering confirmed")
        CANCELLED = "cancelled", _("Gathering cancelled")
        DEADLINE_APPROACHING = "deadline_approaching", _("Registration deadline approaching")
        GATHERING_REMINDER = "gathering_reminder", _("Gathering reminder")

    gathering = models.ForeignKey(
        Gathering,
        verbose_name=_("gathering"),
        related_name="notification_events",
        on_delete=models.CASCADE,
    )
    event = models.CharField(_("event"), max_length=48, choices=Event.choices)
    payload = models.JSONField(_("payload"), default=dict, blank=True)
    created_at = models.DateTimeField(_("created at"), default=timezone.now)

    class Meta:
        verbose_name = _("notification event")
        verbose_name_plural = _("notification events")

import secrets

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


def secure_hash():
    return secrets.token_urlsafe(32)


class Gathering(models.Model):
    class Status(models.TextChoices):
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
    gm_name = models.CharField(_("Your name"), max_length=150, default="unknown")
    game_system = models.CharField(_("game system"), max_length=160)
    campaign = models.CharField(_("campaign"), max_length=200)
    gathering_date = models.DateTimeField(_("gathering date"))
    registration_deadline = models.DateTimeField(_("registration deadline"))
    minimum_players = models.PositiveSmallIntegerField(_("minimum players"), validators=[MinValueValidator(1)])
    location = models.CharField(_("location"), max_length=240, blank=True)
    discord_webhook = models.URLField(_("Discord webhook"), blank=True)
    post_to_discord = models.BooleanField(_("post to Discord"), default=False)
    status = models.CharField(_("status"), max_length=24, choices=Status.choices, default=Status.OPEN)
    deadline_reminder_sent_at = models.DateTimeField(_("deadline reminder sent at"), null=True, blank=True)
    gathering_reminder_sent_at = models.DateTimeField(_("gathering reminder sent at"), null=True, blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        ordering = ["registration_deadline", "gathering_date"]
        verbose_name = _("gathering")
        verbose_name_plural = _("gatherings")

    def __str__(self):
        return f"{self.campaign} ({self.game_system})"

    @property
    def has_met_minimum(self):
        return self.participations.count() >= self.minimum_players

    def public_url(self):
        return reverse("gatherings:participate", kwargs={"public_hash": self.public_hash})

    def admin_url(self):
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


class Participation(models.Model):
    gathering = models.ForeignKey(
        Gathering,
        verbose_name=_("gathering"),
        related_name="participations",
        on_delete=models.CASCADE,
    )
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
            )
        ]

    def __str__(self):
        return f"{self.nickname} for {self.gathering}"

    def clean(self):
        from django.core.exceptions import ValidationError

        if self.notifications_enabled and not self.email:
            raise ValidationError({"email": _("Email is required when notifications are enabled.")})

    @property
    def wants_email(self):
        return self.notifications_enabled and bool(self.email)


class NotificationEvent(models.Model):
    class Event(models.TextChoices):
        PARTICIPANT_JOINED = "participant_joined", _("New participant joined")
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

# Create your models here.

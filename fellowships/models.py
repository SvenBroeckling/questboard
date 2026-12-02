import secrets
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from gatherings.validators import validate_discord_webhook

from .utils import unique_slugify


def secure_invitation_token():
    return secrets.token_urlsafe(32)


INVITATION_VALID_DAYS = 14


def invitation_expiry():
    return timezone.now() + timedelta(days=INVITATION_VALID_DAYS)


class Fellowship(models.Model):
    name = models.CharField(_("name"), max_length=160)
    slug = models.SlugField(_("slug"), max_length=160, unique=True, editable=False)
    description = models.TextField(_("description"), blank=True)
    image = models.ImageField(_("fellowship image"), upload_to="fellowships/", blank=True)
    is_public = models.BooleanField(_("public fellowship"), default=False)
    # A secret: only Fellowship admins may see or change it. Gatherings resolve it when they post
    # instead of copying it, because anyone holding a gathering's admin link sees that gathering's own
    # webhook.
    discord_webhook = models.URLField(_("Discord webhook"), blank=True, validators=[validate_discord_webhook])
    poll_links_admit_members = models.BooleanField(
        _("poll links admit new members"),
        default=False,
        help_text=_("Anyone with the link to an open date poll of this Fellowship can join it as a player."),
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    closed_at = models.DateTimeField(_("closed at"), null=True, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _("fellowship")
        verbose_name_plural = _("fellowships")

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if self._state.adding:
            unique_slugify(self, self.name)
        elif self.slug != type(self).objects.only("slug").get(pk=self.pk).slug:
            raise ValidationError({"slug": _("The fellowship slug cannot be changed.")})
        return super().save(*args, **kwargs)

    @property
    def is_closed(self):
        return self.closed_at is not None

    def get_absolute_url(self):
        return reverse("fellowships:detail", kwargs={"slug": self.slug})

    @classmethod
    def create_for_user(cls, *, user, **kwargs):
        with transaction.atomic():
            fellowship = cls.objects.create(**kwargs)
            FellowshipMembership.objects.create(
                fellowship=fellowship,
                user=user,
                membership_type=FellowshipMembership.Type.ADMIN,
            )
            fellowship.record_activity(FellowshipActivity.Event.CREATED, actor=user)
        return fellowship

    def record_activity(self, event, *, actor=None, gathering=None, payload=None):
        return FellowshipActivity.objects.create(
            fellowship=self,
            gathering=gathering,
            actor=actor,
            event=event,
            payload=payload or {},
        )


class FellowshipMembership(models.Model):
    class Type(models.TextChoices):
        ADMIN = "admin", _("Admin")
        GM = "gm", _("GM")
        PLAYER = "player", _("Player")
        VISITOR = "visitor", _("Visitor")

    fellowship = models.ForeignKey(
        Fellowship,
        verbose_name=_("fellowship"),
        related_name="memberships",
        on_delete=models.CASCADE,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("user"),
        related_name="fellowship_memberships",
        on_delete=models.CASCADE,
    )
    membership_type = models.CharField(
        _("membership type"),
        max_length=16,
        choices=Type.choices,
        default=Type.VISITOR,
    )
    joined_at = models.DateTimeField(_("joined at"), auto_now_add=True)

    class Meta:
        ordering = ["joined_at"]
        constraints = [models.UniqueConstraint(fields=["fellowship", "user"], name="unique_fellowship_membership")]
        verbose_name = _("fellowship membership")
        verbose_name_plural = _("fellowship memberships")

    def __str__(self):
        return f"{self.user} in {self.fellowship}"

    @property
    def is_admin(self):
        return self.membership_type == self.Type.ADMIN


class FellowshipAvailability(models.Model):
    """A member's all-day availability within one Fellowship."""

    fellowship = models.ForeignKey(
        Fellowship,
        verbose_name=_("fellowship"),
        related_name="availabilities",
        on_delete=models.CASCADE,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("user"),
        related_name="fellowship_availabilities",
        on_delete=models.CASCADE,
    )
    date = models.DateField(_("available date"))
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        ordering = ["date"]
        constraints = [
            models.UniqueConstraint(
                fields=["fellowship", "user", "date"],
                name="unique_fellowship_availability",
            )
        ]
        verbose_name = _("fellowship availability")
        verbose_name_plural = _("fellowship availabilities")


class FellowshipAccessRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        APPROVED = "approved", _("Approved")
        REJECTED = "rejected", _("Rejected")

    fellowship = models.ForeignKey(
        Fellowship,
        verbose_name=_("fellowship"),
        related_name="access_requests",
        on_delete=models.CASCADE,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("user"),
        related_name="fellowship_access_requests",
        on_delete=models.CASCADE,
    )
    status = models.CharField(_("status"), max_length=16, choices=Status.choices, default=Status.PENDING)
    requested_at = models.DateTimeField(_("requested at"), auto_now_add=True)
    resolved_at = models.DateTimeField(_("resolved at"), null=True, blank=True)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("resolved by"),
        related_name="resolved_fellowship_access_requests",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )

    class Meta:
        ordering = ["-requested_at"]
        constraints = [models.UniqueConstraint(fields=["fellowship", "user"], name="unique_fellowship_access_request")]
        verbose_name = _("fellowship access request")
        verbose_name_plural = _("fellowship access requests")


class FellowshipInvitation(models.Model):
    fellowship = models.ForeignKey(
        Fellowship,
        verbose_name=_("fellowship"),
        related_name="invitations",
        on_delete=models.CASCADE,
    )
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("invited by"),
        related_name="sent_fellowship_invitations",
        on_delete=models.PROTECT,
    )
    email = models.EmailField(_("email address"), blank=True)
    token = models.CharField(
        _("invitation token"), max_length=96, unique=True, default=secure_invitation_token, editable=False
    )
    expires_at = models.DateTimeField(_("expires at"), default=invitation_expiry)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("accepted by"),
        related_name="accepted_fellowship_invitations",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    accepted_at = models.DateTimeField(_("accepted at"), null=True, blank=True)
    revoked_at = models.DateTimeField(_("revoked at"), null=True, blank=True)
    registration_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("pending registration user"),
        related_name="pending_fellowship_invitations",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("fellowship invitation")
        verbose_name_plural = _("fellowship invitations")

    def __str__(self):
        return f"Invitation to {self.fellowship}"

    @property
    def is_valid(self):
        return (
            (self.is_link_invitation or not self.accepted_at)
            and not self.revoked_at
            and self.expires_at > timezone.now()
            and not self.fellowship.is_closed
        )

    @property
    def is_link_invitation(self):
        return not self.email

    def can_be_accepted_by(self, user):
        return self.is_valid and (
            self.is_link_invitation or not self.registration_user_id or self.registration_user_id == user.pk
        )

    def accept_for_user(self, user):
        with transaction.atomic():
            invitation = type(self).objects.select_for_update().select_related("fellowship").get(pk=self.pk)
            if not invitation.can_be_accepted_by(user):
                return None, False
            membership, created = FellowshipMembership.objects.get_or_create(
                fellowship=invitation.fellowship,
                user=user,
            )
            if not invitation.is_link_invitation:
                invitation.accepted_by = user
                invitation.accepted_at = timezone.now()
                invitation.registration_user = None
                invitation.save(update_fields=["accepted_by", "accepted_at", "registration_user"])
            if created:
                invitation.fellowship.record_activity(FellowshipActivity.Event.MEMBER_JOINED, actor=user)
            invitation.fellowship.record_activity(FellowshipActivity.Event.INVITATION_ACCEPTED, actor=user)
        return invitation.fellowship, created


class FellowshipActivity(models.Model):
    class Event(models.TextChoices):
        CREATED = "created", _("Fellowship created")
        MEMBER_JOINED = "member_joined", _("Member joined")
        MEMBER_REMOVED = "member_removed", _("Member removed")
        MEMBER_TYPE_CHANGED = "member_type_changed", _("Member type changed")
        INVITATION_CREATED = "invitation_created", _("Invitation created")
        INVITATION_REVOKED = "invitation_revoked", _("Invitation revoked")
        INVITATION_ACCEPTED = "invitation_accepted", _("Invitation accepted")
        CLOSED = "closed", _("Fellowship closed")
        GATHERING_CREATED = "gathering_created", _("Gathering created")
        PARTICIPANT_JOINED = "participant_joined", _("Participant joined")
        PARTICIPANT_LEFT = "participant_left", _("Participant left")
        GATHERING_CONFIRMED = "gathering_confirmed", _("Gathering confirmed")
        GATHERING_CANCELLED = "gathering_cancelled", _("Gathering cancelled")

    fellowship = models.ForeignKey(
        Fellowship, verbose_name=_("fellowship"), related_name="activities", on_delete=models.CASCADE
    )
    gathering = models.ForeignKey(
        "gatherings.Gathering",
        verbose_name=_("gathering"),
        related_name="fellowship_activities",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_("actor"),
        related_name="fellowship_activities",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )
    event = models.CharField(_("event"), max_length=48, choices=Event.choices)
    payload = models.JSONField(_("payload"), default=dict, blank=True)
    created_at = models.DateTimeField(_("created at"), default=timezone.now)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("fellowship activity")
        verbose_name_plural = _("fellowship activities")

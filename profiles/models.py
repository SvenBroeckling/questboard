from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils.translation import gettext_lazy as _


class User(AbstractUser):
    name = models.CharField(_("Your name"), max_length=150, default="unknown")
    email = models.EmailField(_("email address"), unique=True)
    avatar = models.ImageField(_("avatar"), upload_to="avatars/", blank=True)
    location = models.CharField(_("location"), max_length=160, blank=True)
    description = models.TextField(_("description"), blank=True)
    is_public = models.BooleanField(_("public profile"), default=False)
    notify_by_email = models.BooleanField(_("notify by email"), default=True)
    notify_by_discord = models.BooleanField(_("notify by Discord"), default=False)
    remind_before_deadline = models.BooleanField(_("remind before deadline"), default=True)
    remind_before_gathering = models.BooleanField(_("remind before gathering"), default=True)

    class Meta:
        verbose_name = _("user")
        verbose_name_plural = _("users")

    def __str__(self):
        return self.get_username()

    @property
    def display_name(self):
        name = self.name.strip()
        return self.get_username() if name.casefold() == "unknown" or not name else name

    def public_url(self):
        return reverse("profiles:public_detail", kwargs={"username": self.username})


class UserRPGPreference(models.Model):
    class Category(models.TextChoices):
        PLAYER_SEEKING_GROUP = "player_seeking_group", _("Looking for a group as Player")
        GROUP_SEEKING_GM = "group_seeking_gm", _("Group looking for a GM")
        GM_AVAILABLE = "gm_available", _("Available as GM")

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="rpg_preferences",
    )
    rpg_system = models.ForeignKey(
        "rpgs.RPGSystem",
        on_delete=models.PROTECT,
        related_name="user_preferences",
    )
    category = models.CharField(max_length=32, choices=Category.choices)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = (
            "category",
            "-rpg_system__popularity_index",
            models.F("rpg_system__curated_rank").asc(nulls_last=True),
            "rpg_system__name",
        )
        constraints = [
            models.UniqueConstraint(
                fields=("user", "rpg_system", "category"),
                name="profiles_unique_user_rpg_preference",
            )
        ]

    def __str__(self):
        return f"{self.user}: {self.rpg_system} ({self.get_category_display()})"


class RPGSystemSuggestion(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", _("Pending")
        APPROVED = "approved", _("Approved")
        REJECTED = "rejected", _("Rejected")

    submitted_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="rpg_system_suggestions",
    )
    suggested_name = models.CharField(max_length=200)
    reference_url = models.URLField(blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    category = models.CharField(max_length=32, choices=UserRPGPreference.Category.choices, null=True, blank=True)
    suggested_system = models.ForeignKey(
        "rpgs.RPGSystem",
        on_delete=models.PROTECT,
        related_name="pending_suggestions",
        null=True,
        blank=True,
    )
    approved_system = models.ForeignKey(
        "rpgs.RPGSystem",
        on_delete=models.PROTECT,
        related_name="approved_suggestions",
        null=True,
        blank=True,
    )
    reviewed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        related_name="reviewed_rpg_system_suggestions",
        null=True,
        blank=True,
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(suggested_name__regex=r"^\s*$"),
                name="profiles_suggestion_name_not_blank",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        models.Q(status="pending")
                        & models.Q(approved_system__isnull=True)
                        & models.Q(reviewed_by__isnull=True)
                        & models.Q(reviewed_at__isnull=True)
                    )
                    | (
                        models.Q(status="rejected")
                        & models.Q(approved_system__isnull=True)
                        & models.Q(reviewed_at__isnull=False)
                    )
                    | (
                        models.Q(status="approved")
                        & models.Q(approved_system__isnull=False)
                        & models.Q(reviewed_at__isnull=False)
                    )
                ),
                name="profiles_suggestion_moderation_shape",
            ),
            models.UniqueConstraint(
                Lower("suggested_name"),
                "submitted_by",
                "category",
                condition=models.Q(status="pending", category__isnull=False),
                name="profiles_unique_pending_suggestion_name_category",
            ),
        ]

    def clean(self):
        super().clean()
        self.suggested_name = (self.suggested_name or "").strip()
        if not self.suggested_name:
            raise ValidationError({"suggested_name": _("Enter a system name.")})
        if "\r" in self.suggested_name or "\n" in self.suggested_name:
            raise ValidationError({"suggested_name": _("System names cannot contain line breaks.")})
        errors = {}
        previous_status = (
            type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if self.pk
            else None
        )
        if self.status == self.Status.APPROVED:
            if self.approved_system_id is None:
                errors["approved_system"] = _("Select the approved RPG system.")
            if self.reviewed_by_id is None and previous_status != self.Status.APPROVED:
                errors["reviewed_by"] = _("An approved suggestion must have a reviewer.")
            if self.reviewed_at is None:
                errors["reviewed_at"] = _("An approved suggestion must have a review time.")
        elif self.status == self.Status.REJECTED:
            if self.approved_system_id is not None:
                errors["approved_system"] = _("A rejected suggestion cannot retain an approved system.")
            if self.reviewed_by_id is None and previous_status != self.Status.REJECTED:
                errors["reviewed_by"] = _("A rejected suggestion must have a reviewer.")
            if self.reviewed_at is None:
                errors["reviewed_at"] = _("A rejected suggestion must have a review time.")
        else:
            if self.approved_system_id is not None:
                errors["approved_system"] = _("A pending suggestion cannot retain an approved system.")
            if self.reviewed_by_id is not None:
                errors["reviewed_by"] = _("A pending suggestion cannot have a reviewer.")
            if self.reviewed_at is not None:
                errors["reviewed_at"] = _("A pending suggestion cannot have a review time.")
        # Old, pre-draft suggestions deliberately remain valid. New draft
        # submissions are validated by the creation service as a complete pair.
        if (self.category is None) != (self.suggested_system_id is None):
            errors["category" if self.category is None else "suggested_system"] = _(
                "Draft suggestions require both a category and an RPG system."
            )
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return self.suggested_name

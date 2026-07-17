from django.contrib.auth.models import AbstractUser
from django.db import models
from django.urls import reverse
from django.utils.translation import gettext_lazy as _


class User(AbstractUser):
    name = models.CharField(_("Your name"), max_length=150, default="unknown")
    email = models.EmailField(_("email address"), unique=True)
    discord_webhook = models.URLField(_("Discord webhook"), blank=True)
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

# Create your models here.

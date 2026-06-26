from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    email = models.EmailField(unique=True)
    discord_webhook = models.URLField(blank=True)
    avatar = models.ImageField(upload_to="avatars/", blank=True)
    location = models.CharField(max_length=160, blank=True)
    description = models.TextField(blank=True)
    notify_by_email = models.BooleanField(default=True)
    notify_by_discord = models.BooleanField(default=False)
    remind_before_deadline = models.BooleanField(default=True)
    remind_before_gathering = models.BooleanField(default=True)

    def __str__(self):
        return self.get_username()

# Create your models here.

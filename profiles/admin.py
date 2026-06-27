from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class QuestBoardUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        (
            "QuestBoard profile",
            {
                "fields": (
                    "name",
                    "nickname",
                    "discord_webhook",
                    "avatar",
                    "location",
                    "description",
                    "notify_by_email",
                    "notify_by_discord",
                    "remind_before_deadline",
                    "remind_before_gathering",
                )
            },
        ),
    )

# Register your models here.

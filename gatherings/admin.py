from django.contrib import admin

from .models import Gathering, NotificationEvent, Participation


class ParticipationInline(admin.TabularInline):
    model = Participation
    extra = 0


@admin.register(Gathering)
class GatheringAdmin(admin.ModelAdmin):
    list_display = (
        "campaign",
        "gm_name",
        "game_system",
        "gathering_date",
        "registration_deadline",
        "minimum_players",
        "maximum_players",
        "image",
        "status",
        "creator",
    )
    list_filter = ("status", "game_system")
    search_fields = ("campaign", "game_system", "location")
    inlines = [ParticipationInline]


@admin.register(Participation)
class ParticipationAdmin(admin.ModelAdmin):
    list_display = ("nickname", "gathering", "user", "email", "notifications_enabled", "created_at")
    search_fields = ("nickname", "email", "gathering__campaign", "user__username")


@admin.register(NotificationEvent)
class NotificationEventAdmin(admin.ModelAdmin):
    list_display = ("event", "gathering", "created_at")
    list_filter = ("event",)

# Register your models here.

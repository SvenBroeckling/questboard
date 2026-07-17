from django.contrib import admin

from .models import Gathering, NotificationEvent, Participation, SchedulingDateSelection, SchedulingDateSuggestion


class ParticipationInline(admin.TabularInline):
    model = Participation
    extra = 0


class SchedulingDateSuggestionInline(admin.TabularInline):
    model = SchedulingDateSuggestion
    extra = 0


@admin.register(Gathering)
class GatheringAdmin(admin.ModelAdmin):
    list_display = (
        "session_name",
        "gm_name",
        "game_system",
        "gathering_day",
        "gathering_time",
        "registration_deadline",
        "minimum_players",
        "maximum_players",
        "image",
        "status",
        "creator",
        "fellowship",
    )
    list_filter = ("status", "game_system")
    search_fields = ("session_name", "game_system", "location")
    inlines = [SchedulingDateSuggestionInline, ParticipationInline]


@admin.register(Participation)
class ParticipationAdmin(admin.ModelAdmin):
    list_display = ("nickname", "gathering", "user", "email", "notifications_enabled", "created_at")
    search_fields = ("nickname", "email", "gathering__session_name", "user__username")


@admin.register(SchedulingDateSuggestion)
class SchedulingDateSuggestionAdmin(admin.ModelAdmin):
    list_display = ("gathering", "date", "time", "created_at")
    list_filter = ("date",)
    search_fields = ("gathering__session_name",)


@admin.register(SchedulingDateSelection)
class SchedulingDateSelectionAdmin(admin.ModelAdmin):
    list_display = ("participation", "suggestion", "created_at")
    search_fields = ("participation__nickname", "suggestion__gathering__session_name")


@admin.register(NotificationEvent)
class NotificationEventAdmin(admin.ModelAdmin):
    list_display = ("event", "gathering", "created_at")
    list_filter = ("event",)

# Register your models here.

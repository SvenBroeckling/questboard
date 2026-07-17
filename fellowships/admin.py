from django.contrib import admin

from .models import Fellowship, FellowshipAccessRequest, FellowshipActivity, FellowshipInvitation, FellowshipMembership


class MembershipInline(admin.TabularInline):
    model = FellowshipMembership
    extra = 0


@admin.register(Fellowship)
class FellowshipAdmin(admin.ModelAdmin):
    list_display = ("name", "created_at", "closed_at")
    list_filter = ("closed_at",)
    search_fields = ("name",)
    inlines = [MembershipInline]


@admin.register(FellowshipInvitation)
class FellowshipInvitationAdmin(admin.ModelAdmin):
    list_display = ("fellowship", "email", "invited_by", "expires_at", "accepted_at", "revoked_at")
    list_filter = ("accepted_at", "revoked_at")
    search_fields = ("email", "fellowship__name")


@admin.register(FellowshipAccessRequest)
class FellowshipAccessRequestAdmin(admin.ModelAdmin):
    list_display = ("fellowship", "user", "status", "requested_at", "resolved_at", "resolved_by")
    list_filter = ("status",)
    search_fields = ("user__username", "fellowship__name")


@admin.register(FellowshipActivity)
class FellowshipActivityAdmin(admin.ModelAdmin):
    list_display = ("event", "fellowship", "gathering", "actor", "created_at")
    list_filter = ("event",)

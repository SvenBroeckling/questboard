from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.db.models import Case, IntegerField, Value, When
from django.utils import timezone

from .models import RPGSystemSuggestion, User, UserRPGPreference


@admin.register(User)
class QuestBoardUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        (
            "QuestBoard profile",
            {
                "fields": (
                    "name",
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


@admin.register(UserRPGPreference)
class UserRPGPreferenceAdmin(admin.ModelAdmin):
    list_display = ("user", "rpg_system", "category", "created_at")
    list_filter = ("category",)
    search_fields = ("user__username", "user__email", "rpg_system__name")
    autocomplete_fields = ("user", "rpg_system")
    list_select_related = ("user", "rpg_system")


@admin.register(RPGSystemSuggestion)
class RPGSystemSuggestionAdmin(admin.ModelAdmin):
    list_display = ("suggested_name", "submitted_by", "status", "approved_system", "created_at")
    list_filter = ("status", "created_at")
    search_fields = ("suggested_name", "reference_url", "notes", "submitted_by__username")
    autocomplete_fields = ("submitted_by", "approved_system")
    readonly_fields = ("reviewed_by", "reviewed_at", "created_at")
    list_select_related = ("submitted_by", "approved_system", "reviewed_by")
    ordering = (
        Case(
            When(status=RPGSystemSuggestion.Status.PENDING, then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        ),
        "-created_at",
    )

    @staticmethod
    def _apply_moderation_transition(
        obj, previous_status, reviewer, *, stamp_transition=True
    ):
        if obj.status == obj.Status.PENDING:
            obj.approved_system = None
            obj.reviewed_by = None
            obj.reviewed_at = None
        elif obj.status == obj.Status.REJECTED:
            obj.approved_system = None
            if previous_status != obj.Status.REJECTED and stamp_transition:
                obj.reviewed_by = reviewer
                obj.reviewed_at = timezone.now()
        elif (
            obj.status == obj.Status.APPROVED
            and previous_status != obj.Status.APPROVED
            and stamp_transition
        ):
            obj.reviewed_by = reviewer
            obj.reviewed_at = timezone.now()

    def get_form(self, request, obj=None, **kwargs):
        previous_status = obj.status if obj else None
        base_form = super().get_form(request, obj, **kwargs)
        apply_transition = self._apply_moderation_transition

        class ModerationForm(base_form):
            def clean(self):
                cleaned_data = super().clean()
                status = cleaned_data.get("status")
                if status:
                    self.instance.status = status
                    if status != RPGSystemSuggestion.Status.APPROVED:
                        cleaned_data["approved_system"] = None
                        self.instance.approved_system = None
                    apply_transition(self.instance, previous_status, request.user)
                    self._moderation_transition_applied = True
                return cleaned_data

        return ModerationForm

    def save_model(self, request, obj, form, change):
        previous_status = (
            type(obj).objects.filter(pk=obj.pk).values_list("status", flat=True).first()
            if change
            else None
        )
        self._apply_moderation_transition(
            obj,
            previous_status,
            request.user,
            stamp_transition=not getattr(form, "_moderation_transition_applied", False),
        )
        super().save_model(request, obj, form, change)

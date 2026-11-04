from django import forms
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin
from django.core.exceptions import ValidationError
from django.db import IntegrityError, router, transaction
from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from rpgs.models import RPGLink, RPGSystem

from .models import RPGSystemSuggestion, User, UserRPGPreference


class RPGSystemSuggestionModerationForm(forms.ModelForm):
    expected_status = forms.CharField(required=False, widget=forms.HiddenInput())

    class Meta:
        model = RPGSystemSuggestion
        fields = "__all__"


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
    form = RPGSystemSuggestionModerationForm
    list_display = (
        "suggested_name",
        "submitted_by",
        "category",
        "status",
        "suggested_system",
        "approved_system",
        "created_at",
    )
    list_filter = ("status", "created_at")
    search_fields = ("suggested_name", "reference_url", "notes", "submitted_by__username")
    autocomplete_fields = ("submitted_by", "suggested_system", "approved_system")
    readonly_fields = ("suggested_system", "reviewed_by", "reviewed_at", "created_at")
    list_select_related = ("submitted_by", "suggested_system", "approved_system", "reviewed_by")
    ordering = (
        Case(
            When(status=RPGSystemSuggestion.Status.PENDING, then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        ),
        "-created_at",
    )
    actions = ("accept_selected_suggestions",)

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        if obj and obj.suggested_system_id:
            return (*fields, "suggested_name", "category")
        return fields

    @staticmethod
    def _next_slug(name):
        base_slug = slugify(name) or "rpg-system"
        base_slug = base_slug[:160]
        suffix = 1
        while True:
            suffix_text = "" if suffix == 1 else f"-{suffix}"
            candidate = f"{base_slug[: 160 - len(suffix_text)]}{suffix_text}"
            if not RPGSystem.objects.filter(slug=candidate).exists():
                return candidate
            suffix += 1

    @classmethod
    def _get_or_create_system(cls, name):
        matching_ids = (
            RPGSystem.objects.filter(
                Q(name__iexact=name) | Q(original_name__iexact=name) | Q(aliases__name__iexact=name)
            )
            .values_list("pk", flat=True)
            .distinct()
        )
        matches = list(RPGSystem.objects.select_for_update().filter(pk__in=matching_ids))
        if len(matches) > 1:
            raise ValidationError("Ambiguous RPG system match.")
        if matches:
            return matches[0]

        # The unique slug serializes concurrent attempts to add the same
        # canonical name. Retry the lookup after a slug uniqueness conflict.
        while True:
            system = RPGSystem(
                slug=cls._next_slug(name),
                name=name,
                kind=RPGSystem.Kind.FAMILY,
                lifecycle_status=RPGSystem.LifecycleStatus.UNKNOWN,
                is_active=True,
            )
            system.full_clean(validate_unique=False)
            try:
                with transaction.atomic():
                    system.save()
                return system
            except IntegrityError as err:
                matching_ids = (
                    RPGSystem.objects.filter(
                        Q(name__iexact=name) | Q(original_name__iexact=name) | Q(aliases__name__iexact=name)
                    )
                    .values_list("pk", flat=True)
                    .distinct()
                )
                matches = list(RPGSystem.objects.select_for_update().filter(pk__in=matching_ids))
                if len(matches) > 1:
                    raise ValidationError("Ambiguous RPG system match.") from err
                if matches:
                    return matches[0]

    @staticmethod
    def _active_matching_system(name, excluding_pk=None):
        matching_ids = (
            RPGSystem.objects.filter(
                Q(name__iexact=name) | Q(original_name__iexact=name) | Q(aliases__name__iexact=name),
                is_active=True,
            )
            .values_list("pk", flat=True)
            .distinct()
        )
        if excluding_pk:
            matching_ids = matching_ids.exclude(pk=excluding_pk)
        # Lock only RPGSystem rows. Locking the alias join is invalid on
        # PostgreSQL when the OR condition produces an outer join.
        matches = list(RPGSystem.objects.select_for_update().filter(pk__in=matching_ids))
        if len(matches) > 1:
            raise ValidationError("Ambiguous RPG system match.")
        return matches[0] if matches else None

    def _accept_suggestion(self, suggestion, reviewer, systems_by_name):
        """Approve one locked suggestion, preserving a submitter's draft preference."""
        suggestion.full_clean()
        canonical_name = suggestion.suggested_name.casefold()
        system = systems_by_name.get(canonical_name)
        if system is None:
            if suggestion.suggested_system_id:
                draft = RPGSystem.objects.select_for_update().get(pk=suggestion.suggested_system_id)
                system = self._active_matching_system(suggestion.suggested_name, excluding_pk=draft.pk)
                if system is None:
                    draft.is_active = True
                    draft.full_clean()
                    draft.save(update_fields=["is_active", "updated_at"])
                    system = draft
            else:
                system = self._get_or_create_system(suggestion.suggested_name)
            systems_by_name[canonical_name] = system
        if suggestion.suggested_system_id and system.pk != suggestion.suggested_system_id:
            draft = RPGSystem.objects.select_for_update().get(pk=suggestion.suggested_system_id)
            # Move the category preference without violating its unique
            # constraint if the owner already selected the active system.
            draft_preferences = UserRPGPreference.objects.filter(
                user=suggestion.submitted_by, rpg_system=draft, category=suggestion.category
            )
            if draft_preferences.exists():
                UserRPGPreference.objects.get_or_create(
                    user=suggestion.submitted_by, rpg_system=system, category=suggestion.category
                )
                draft_preferences.delete()
            if draft.is_active:
                draft.is_active = False
                draft.save(update_fields=["is_active", "updated_at"])
        if suggestion.reference_url:
            self._add_reference_link(system, suggestion.reference_url)
        suggestion.status = suggestion.Status.APPROVED
        suggestion.approved_system = system
        suggestion.reviewed_by = reviewer
        suggestion.reviewed_at = timezone.now()
        suggestion.full_clean()
        suggestion.save()

    @staticmethod
    def _add_reference_link(system, url):
        if RPGLink.objects.filter(system=system, url=url).exists():
            return
        link = RPGLink(
            system=system,
            url=url,
            kind=RPGLink.Kind.REFERENCE,
            label="Suggested reference",
        )
        link.full_clean(validate_unique=False)
        try:
            with transaction.atomic():
                link.save()
        except IntegrityError:
            # Another moderator may have added the same unique link first.
            if not RPGLink.objects.filter(system=system, url=url).exists():
                raise

    @admin.action(
        description=_("Accept selected suggestions and create RPG systems"),
        permissions=["change"],
    )
    def accept_selected_suggestions(self, request, queryset):
        try:
            with transaction.atomic():
                selected_count = queryset.count()
                pending_suggestions = list(
                    queryset.filter(status=RPGSystemSuggestion.Status.PENDING)
                    .select_related(None)
                    .select_for_update(of=("self",))
                    .order_by("pk")
                )
                systems_by_name = {}
                for suggestion in pending_suggestions:
                    self._accept_suggestion(suggestion, request.user, systems_by_name)
        except (IntegrityError, ValidationError):
            self.message_user(
                request,
                _("Could not accept selected suggestions. No changes were made."),
                messages.ERROR,
            )
            return

        accepted_count = len(pending_suggestions)
        skipped_count = selected_count - accepted_count
        if accepted_count:
            self.message_user(
                request,
                ngettext(
                    "Accepted %(count)d suggestion and created or reused its RPG system.",
                    "Accepted %(count)d suggestions and created or reused their RPG systems.",
                    accepted_count,
                )
                % {"count": accepted_count},
                messages.SUCCESS,
            )
        if skipped_count:
            self.message_user(
                request,
                ngettext(
                    "Skipped %(count)d suggestion that was already moderated.",
                    "Skipped %(count)d suggestions that were already moderated.",
                    skipped_count,
                )
                % {"count": skipped_count},
                messages.WARNING,
            )

    @staticmethod
    def _apply_moderation_transition(obj, previous_status, reviewer, *, stamp_transition=True):
        if obj.status == obj.Status.PENDING:
            obj.approved_system = None
            obj.reviewed_by = None
            obj.reviewed_at = None
        elif obj.status == obj.Status.REJECTED:
            obj.approved_system = None
            if previous_status != obj.Status.REJECTED and stamp_transition:
                obj.reviewed_by = reviewer
                obj.reviewed_at = timezone.now()
        elif obj.status == obj.Status.APPROVED and previous_status != obj.Status.APPROVED and stamp_transition:
            obj.reviewed_by = reviewer
            obj.reviewed_at = timezone.now()

    def get_form(self, request, obj=None, **kwargs):
        previous_status = obj.status if obj else None
        base_form = super().get_form(request, obj, **kwargs)
        apply_transition = self._apply_moderation_transition

        class ModerationForm(base_form):
            def __init__(self, *args, **form_kwargs):
                super().__init__(*args, **form_kwargs)
                if obj:
                    self.fields["expected_status"].required = True
                    self.initial.setdefault("expected_status", previous_status)
                else:
                    self.fields.pop("expected_status")

            def clean(self):
                cleaned_data = super().clean()
                if obj and cleaned_data.get("expected_status") != previous_status:
                    raise ValidationError(
                        _("This suggestion's status changed while you were editing it. Reload and try again.")
                    )
                status = cleaned_data.get("status")
                if status:
                    if (
                        obj
                        and obj.suggested_system_id
                        and previous_status == RPGSystemSuggestion.Status.PENDING
                        and status == RPGSystemSuggestion.Status.APPROVED
                    ):
                        self.add_error(
                            "status",
                            _("Accept private draft suggestions with the bulk acceptance action."),
                        )
                        return cleaned_data
                    self.instance.status = status
                    if status != RPGSystemSuggestion.Status.APPROVED:
                        cleaned_data["approved_system"] = None
                        self.instance.approved_system = None
                    apply_transition(self.instance, previous_status, request.user)
                    self._moderation_transition_applied = True
                return cleaned_data

        return ModerationForm

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        if request.method == "POST" and object_id is not None:
            database = router.db_for_write(self.model)
            with transaction.atomic(using=database):
                try:
                    self.model._default_manager.select_for_update().using(database).get(pk=object_id)
                except self.model.DoesNotExist:
                    pass
                return super().changeform_view(request, object_id, form_url, extra_context)
        return super().changeform_view(request, object_id, form_url, extra_context)

    def save_model(self, request, obj, form, change):
        previous_status = (
            type(obj).objects.filter(pk=obj.pk).values_list("status", flat=True).first() if change else None
        )
        self._apply_moderation_transition(
            obj,
            previous_status,
            request.user,
            stamp_transition=not getattr(form, "_moderation_transition_applied", False),
        )
        super().save_model(request, obj, form, change)

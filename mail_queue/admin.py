from django.contrib import admin
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _

from .models import Attachment, Email


class AttachmentInline(admin.StackedInline):
    model = Attachment
    extra = 0
    fields = ("filename", "content_type", "params", "inline")
    readonly_fields = fields
    can_delete = False


class IsSentListFilter(admin.SimpleListFilter):
    title = _("is sent")
    parameter_name = "sent"

    def lookups(self, request, model_admin):
        return (("yes", _("Yes")), ("no", _("No")))

    def queryset(self, request, queryset):
        if self.value() == "yes":
            return queryset.filter(sent_at__isnull=False)
        if self.value() == "no":
            return queryset.filter(sent_at__isnull=True)
        return queryset


@admin.action(description=_("Send again now"))
def resend_email(modeladmin, request, queryset):
    for email in queryset:
        email.deliver()


@admin.action(description=_("Queue again"))
def queue_email(modeladmin, request, queryset):
    queryset.queue()


@admin.register(Email)
class EmailAdmin(admin.ModelAdmin):
    list_display = ("subject", "receivers", "queued_at", "last_try_at", "sent_at", "is_sent")
    list_filter = ("created_at", "queued_at", "sent_at", IsSentListFilter)
    search_fields = ("subject", "text", "receivers")
    raw_id_fields = ("created_by",)
    readonly_fields = (
        "created_at",
        "queued_at",
        "requeue_count",
        "gave_up_at",
        "sent_at",
        "last_try_at",
        "last_result_display",
    )
    inlines = [AttachmentInline]
    actions = [queue_email, resend_email]
    fieldsets = [
        (_("Info"), {"fields": ("created_at", "created_by", "eta")}),
        (_("Mail"), {"fields": ("from_email", "receivers", "reply_receivers", "subject", "text", "html", "headers")}),
        (
            _("Status"),
            {"fields": ("queued_at", "requeue_count", "gave_up_at", "sent_at", "last_try_at", "last_result_display")},
        ),
    ]

    @admin.display(boolean=True, description=_("sent"))
    def is_sent(self, email):
        return email.is_sent()

    @admin.display(description=_("last result"))
    def last_result_display(self, email):
        # A traceback, shown preformatted and escaped.
        return format_html("<pre>{}</pre>", email.last_result)

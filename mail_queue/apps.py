from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class MailQueueConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "mail_queue"
    verbose_name = _("Mail queue")

    def ready(self):
        from . import checks  # noqa: F401

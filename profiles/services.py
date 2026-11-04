import logging

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.mail import BadHeaderError, EmailMultiAlternatives
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.text import slugify
from django.utils.translation import gettext as _

from rpgs.models import RPGSystem

from .models import RPGSystemSuggestion, User, UserRPGPreference

logger = logging.getLogger(__name__)


def _next_slug(name):
    base = (slugify(name) or "rpg-system")[:160]
    number = 1
    while True:
        suffix = "" if number == 1 else f"-{number}"
        candidate = f"{base[: 160 - len(suffix)]}{suffix}"
        if not RPGSystem.objects.filter(slug=candidate).exists():
            return candidate
        number += 1


@transaction.atomic
def create_private_rpg_suggestion(*, user, name, category, reference_url="", notes=""):
    """Create the private catalog draft and its sole initial preference."""
    name = (name or "").strip()
    if not name:
        raise ValidationError({"suggested_name": _("Enter a system name.")})
    if category not in UserRPGPreference.Category.values:
        raise ValidationError({"category": _("Select a valid preference category.")})
    if RPGSystemSuggestion.objects.filter(
        submitted_by=user,
        status=RPGSystemSuggestion.Status.PENDING,
        category=category,
        suggested_name__iexact=name,
    ).exists():
        raise ValidationError({"suggested_name": _("You already have this suggestion pending review.")})

    # Slug uniqueness is the durable concurrency guard; retry if another
    # transaction claims the candidate between lookup and insert.
    while True:
        system = RPGSystem(
            slug=_next_slug(name),
            name=name,
            kind=RPGSystem.Kind.FAMILY,
            lifecycle_status=RPGSystem.LifecycleStatus.UNKNOWN,
            is_active=False,
        )
        system.full_clean(validate_unique=False)
        try:
            with transaction.atomic():
                system.save()
            break
        except IntegrityError:
            continue
    suggestion = RPGSystemSuggestion(
        submitted_by=user,
        suggested_name=name,
        category=category,
        suggested_system=system,
        reference_url=(reference_url or "").strip(),
        notes=(notes or "").strip(),
    )
    suggestion.full_clean()
    try:
        # The savepoint keeps the enclosing transaction usable long enough to
        # turn a concurrent partial-unique conflict into a form error.
        with transaction.atomic():
            suggestion.save()
    except IntegrityError as err:
        raise ValidationError({"suggested_name": _("You already have this suggestion pending review.")}) from err
    UserRPGPreference.objects.create(user=user, rpg_system=system, category=category)
    return suggestion


def notify_staff_of_rpg_suggestion(*, suggestion, request):
    """Send one workflow alert per active staff address, without recipients leaking."""
    recipients = list(
        User.objects.filter(is_active=True, is_staff=True).exclude(email="").values_list("email", flat=True)
    )
    if not recipients:
        return
    try:
        context = {
            "suggestion": suggestion,
            "admin_list_url": request.build_absolute_uri(reverse("admin:profiles_rpgsystemsuggestion_changelist")),
            "admin_change_url": request.build_absolute_uri(
                reverse("admin:profiles_rpgsystemsuggestion_change", args=[suggestion.pk])
            ),
        }
        subject = _("New RPG system suggestion: %(name)s") % {"name": suggestion.suggested_name}
        text = render_to_string("profiles/email/rpg_suggestion_staff.txt", context)
        html = render_to_string("profiles/email/rpg_suggestion_staff.html", context)
        for recipient in recipients:
            message = EmailMultiAlternatives(subject, text, settings.DEFAULT_FROM_EMAIL, [recipient])
            message.attach_alternative(html, "text/html")
            message.send(fail_silently=True)
    except BadHeaderError:
        logger.warning("Invalid header in staff alert for RPG system suggestion %s", suggestion.pk)
    except Exception:
        logger.exception("Could not send staff alert for RPG system suggestion %s", suggestion.pk)

from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import slugify


def unique_slugify(instance, value, slug_field_name="slug"):
    """Set a unique, length-safe slug on ``instance`` from ``value``."""
    slug_field = instance._meta.get_field(slug_field_name)
    base_slug = slugify(value) or "fellowship"
    base_slug = base_slug[: slug_field.max_length]
    slug = base_slug
    suffix = 2
    queryset = type(instance)._default_manager.all()
    if instance.pk:
        queryset = queryset.exclude(pk=instance.pk)

    while queryset.filter(**{slug_field_name: slug}).exists():
        suffix_text = f"-{suffix}"
        slug = f"{base_slug[: slug_field.max_length - len(suffix_text)]}{suffix_text}"
        suffix += 1

    setattr(instance, slug_field_name, slug)


def safe_next_url(request, fallback):
    """The ``next`` target of a POST or GET if it stays on this site, otherwise ``fallback``."""
    target = request.POST.get("next") or request.GET.get("next")
    if target and url_has_allowed_host_and_scheme(
        target, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return target
    return fallback

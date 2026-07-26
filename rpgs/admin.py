from django.contrib import admin

from .models import (
    CatalogLanguage,
    Genre,
    LanguageAvailability,
    PopularitySnapshot,
    RPGAlias,
    RPGLink,
    RPGSystem,
    WikipediaArticleMapping,
)


class AliasInline(admin.TabularInline):
    model = RPGAlias
    extra = 0


class LinkInline(admin.TabularInline):
    model = RPGLink
    extra = 0


class LanguageInline(admin.TabularInline):
    model = LanguageAvailability
    extra = 0


class WikipediaMappingInline(admin.TabularInline):
    model = WikipediaArticleMapping
    extra = 0


class SnapshotInline(admin.TabularInline):
    model = PopularitySnapshot
    extra = 0
    can_delete = False
    max_num = 0
    fields = (
        "as_of",
        "pageviews_365d",
        "wikipedia_language_count",
        "score",
        "evidence_status",
        "provider_complete",
        "created_at",
    )
    readonly_fields = fields
    ordering = ("-as_of",)

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(RPGSystem)
class RPGSystemAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "kind",
        "parent",
        "publisher",
        "lifecycle_status",
        "popularity_index",
        "curated_rank",
        "evidence_status",
        "is_active",
    )
    list_filter = ("kind", "lifecycle_status", "evidence_status", "is_active", "genres")
    search_fields = ("name", "original_name", "slug", "publisher", "wikidata_id", "aliases__name")
    autocomplete_fields = ("parent",)
    filter_horizontal = ("genres",)
    readonly_fields = ("popularity_index", "popularity_updated_at", "evidence_status", "created_at", "updated_at")
    inlines = [AliasInline, LinkInline, LanguageInline, WikipediaMappingInline, SnapshotInline]

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj:
            fields.append("slug")
        return fields


@admin.register(Genre)
class GenreAdmin(admin.ModelAdmin):
    list_display = ("name", "slug")
    search_fields = ("name", "slug")


@admin.register(CatalogLanguage)
class CatalogLanguageAdmin(admin.ModelAdmin):
    list_display = ("name", "code")
    search_fields = ("name", "code")


@admin.register(LanguageAvailability)
class LanguageAvailabilityAdmin(admin.ModelAdmin):
    list_display = ("system", "language", "status", "source_url")
    list_filter = ("status", "language")
    search_fields = ("system__name", "language__name", "language__code")
    autocomplete_fields = ("system",)


@admin.register(RPGAlias)
class RPGAliasAdmin(admin.ModelAdmin):
    list_display = ("name", "system", "language_code")
    search_fields = ("name", "system__name")
    autocomplete_fields = ("system",)


@admin.register(RPGLink)
class RPGLinkAdmin(admin.ModelAdmin):
    list_display = ("label", "system", "kind", "url")
    list_filter = ("kind",)
    search_fields = ("label", "system__name", "url")
    autocomplete_fields = ("system",)


@admin.register(WikipediaArticleMapping)
class WikipediaArticleMappingAdmin(admin.ModelAdmin):
    list_display = ("system", "language_code", "title", "page_id", "is_approved")
    list_filter = ("is_approved", "language_code")
    search_fields = ("system__name", "title", "page_id")
    autocomplete_fields = ("system",)


@admin.register(PopularitySnapshot)
class PopularitySnapshotAdmin(admin.ModelAdmin):
    list_display = ("system", "as_of", "score", "evidence_status", "provider_complete")
    list_filter = ("as_of", "evidence_status", "provider_complete")
    search_fields = ("system__name", "system__slug")
    readonly_fields = (
        "system",
        "as_of",
        "pageviews_365d",
        "wikipedia_language_count",
        "score",
        "evidence_status",
        "provider_complete",
        "details",
        "created_at",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

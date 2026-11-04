from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

bcp47_validator = RegexValidator(
    regex=r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$",
    message=_("Enter a valid BCP-47 language code."),
)
wikidata_validator = RegexValidator(
    regex=r"^Q[1-9][0-9]*$",
    message=_("Enter a Wikidata item ID such as Q123."),
)


class RPGSystem(models.Model):
    class Kind(models.TextChoices):
        FAMILY = "family", _("Family")
        EDITION = "edition", _("Edition")

    class LifecycleStatus(models.TextChoices):
        ACTIVE = "active", _("Active")
        OUT_OF_PRINT = "out_of_print", _("Out of print")
        SUPERSEDED = "superseded", _("Superseded")
        ANNOUNCED = "announced", _("Announced")
        UNKNOWN = "unknown", _("Unknown")

    class EvidenceStatus(models.TextChoices):
        COMPLETE = "complete", _("Complete")
        PARTIAL = "partial", _("Partial")
        INHERITED = "inherited", _("Inherited")
        NONE = "none", _("None")
        STALE = "stale", _("Stale")

    slug = models.SlugField(_("slug"), max_length=160, unique=True)
    kind = models.CharField(_("kind"), max_length=12, choices=Kind.choices, default=Kind.FAMILY)
    parent = models.ForeignKey(
        "self",
        verbose_name=_("parent family"),
        related_name="editions",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        limit_choices_to={"kind": Kind.FAMILY},
    )
    name = models.CharField(_("canonical name"), max_length=200)
    original_name = models.CharField(_("original name"), max_length=200, blank=True)
    summary = models.TextField(_("summary"), blank=True)
    publisher = models.CharField(_("publisher"), max_length=200, blank=True)
    first_release_year = models.PositiveSmallIntegerField(
        _("first release year"), null=True, blank=True, validators=[MinValueValidator(1900), MaxValueValidator(2200)]
    )
    lifecycle_status = models.CharField(
        _("lifecycle status"),
        max_length=20,
        choices=LifecycleStatus.choices,
        default=LifecycleStatus.UNKNOWN,
    )
    official_url = models.URLField(_("official URL"), blank=True)
    wikidata_id = models.CharField(
        _("Wikidata ID"),
        max_length=16,
        null=True,
        blank=True,
        unique=True,
        validators=[wikidata_validator],
    )
    is_active = models.BooleanField(_("active"), default=True)
    metadata_checked_at = models.DateTimeField(_("metadata checked at"), null=True, blank=True)
    popularity_index = models.PositiveSmallIntegerField(
        _("popularity index"),
        default=0,
        db_index=True,
        validators=[MinValueValidator(0), MaxValueValidator(1000)],
    )
    curated_rank = models.PositiveIntegerField(
        _("curated fallback rank"),
        null=True,
        blank=True,
        db_index=True,
        validators=[MinValueValidator(1)],
        help_text=_("Editorial fallback ordering used before popularity data is available or when scores tie."),
    )
    popularity_updated_at = models.DateTimeField(_("popularity updated at"), null=True, blank=True)
    evidence_status = models.CharField(
        _("evidence status"),
        max_length=12,
        choices=EvidenceStatus.choices,
        default=EvidenceStatus.NONE,
    )
    genres = models.ManyToManyField("Genre", verbose_name=_("genres"), related_name="systems", blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        ordering = [
            models.F("popularity_index").desc(),
            models.F("curated_rank").asc(nulls_last=True),
            "name",
        ]
        verbose_name = _("RPG system")
        verbose_name_plural = _("RPG systems")
        constraints = [
            models.CheckConstraint(
                condition=(Q(kind="family", parent__isnull=True) | Q(kind="edition", parent__isnull=False)),
                name="rpg_family_edition_parent_shape",
            ),
            models.CheckConstraint(
                condition=Q(popularity_index__gte=0, popularity_index__lte=1000),
                name="rpg_popularity_0_1000",
            ),
            models.CheckConstraint(
                condition=Q(curated_rank__isnull=True) | Q(curated_rank__gte=1),
                name="rpg_curated_rank_positive",
            ),
            models.CheckConstraint(
                condition=Q(first_release_year__isnull=True)
                | Q(first_release_year__gte=1900, first_release_year__lte=2200),
                name="rpg_release_year_range",
            ),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        super().clean()
        if self.parent_id and self.parent_id == self.pk:
            raise ValidationError({"parent": _("An RPG system cannot be its own parent.")})
        if self.kind == self.Kind.FAMILY and self.parent_id:
            raise ValidationError({"parent": _("An RPG family cannot have a parent.")})
        if self.kind == self.Kind.EDITION:
            if not self.parent_id:
                raise ValidationError({"parent": _("An RPG edition must have a parent family.")})
            if self.parent and self.parent.kind != self.Kind.FAMILY:
                raise ValidationError({"parent": _("An RPG edition's parent must be a family.")})

    def save(self, *args, **kwargs):
        if self.pk:
            original_slug = type(self).objects.filter(pk=self.pk).values_list("slug", flat=True).first()
            if original_slug is not None and original_slug != self.slug:
                raise ValidationError({"slug": _("The slug cannot be changed after creation.")})
        return super().save(*args, **kwargs)


class Genre(models.Model):
    slug = models.SlugField(_("slug"), max_length=64, unique=True)
    name = models.CharField(_("name"), max_length=100, unique=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _("genre")
        verbose_name_plural = _("genres")

    def __str__(self):
        return self.name


class CatalogLanguage(models.Model):
    code = models.CharField(_("BCP-47 code"), max_length=35, unique=True, validators=[bcp47_validator])
    name = models.CharField(_("name"), max_length=100)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _("catalog language")
        verbose_name_plural = _("catalog languages")

    def __str__(self):
        return f"{self.name} ({self.code})"


class LanguageAvailability(models.Model):
    class Status(models.TextChoices):
        ORIGINAL = "original", _("Original language")
        OFFICIAL = "official", _("Official translation")
        PARTIAL = "partial", _("Partial translation")
        PLANNED = "planned", _("Planned")
        UNOFFICIAL = "unofficial", _("Unofficial translation")

    system = models.ForeignKey(
        RPGSystem, verbose_name=_("RPG system"), related_name="language_availability", on_delete=models.CASCADE
    )
    language = models.ForeignKey(
        CatalogLanguage, verbose_name=_("language"), related_name="system_availability", on_delete=models.PROTECT
    )
    status = models.CharField(_("availability status"), max_length=12, choices=Status.choices)
    source_url = models.URLField(_("source URL"), blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        ordering = ["system", "language"]
        verbose_name = _("language availability")
        verbose_name_plural = _("language availability")
        constraints = [models.UniqueConstraint(fields=["system", "language"], name="unique_rpg_language")]
        indexes = [models.Index(fields=["language", "status"], name="rpg_lang_status_idx")]

    def __str__(self):
        return f"{self.system}: {self.language}"


class RPGAlias(models.Model):
    system = models.ForeignKey(
        RPGSystem, verbose_name=_("RPG system"), related_name="aliases", on_delete=models.CASCADE
    )
    name = models.CharField(_("alias"), max_length=200)
    language_code = models.CharField(_("language code"), max_length=35, blank=True, validators=[bcp47_validator])
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = _("RPG alias")
        verbose_name_plural = _("RPG aliases")
        constraints = [models.UniqueConstraint(fields=["system", "name", "language_code"], name="unique_rpg_alias")]
        indexes = [models.Index(fields=["name"], name="rpg_alias_name_idx")]

    def __str__(self):
        return self.name


class RPGLink(models.Model):
    class Kind(models.TextChoices):
        OFFICIAL = "official", _("Official")
        PUBLISHER = "publisher", _("Publisher")
        SRD = "srd", _("System reference document")
        REFERENCE = "reference", _("Reference")
        ARCHIVE = "archive", _("Archive")

    system = models.ForeignKey(RPGSystem, verbose_name=_("RPG system"), related_name="links", on_delete=models.CASCADE)
    kind = models.CharField(_("link kind"), max_length=12, choices=Kind.choices)
    label = models.CharField(_("label"), max_length=120)
    url = models.URLField(_("URL"), max_length=500)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)

    class Meta:
        ordering = ["kind", "label"]
        verbose_name = _("RPG link")
        verbose_name_plural = _("RPG links")
        constraints = [models.UniqueConstraint(fields=["system", "url"], name="unique_rpg_link_url")]
        indexes = [models.Index(fields=["kind"], name="rpg_link_kind_idx")]

    def __str__(self):
        return self.label


class WikipediaArticleMapping(models.Model):
    system = models.ForeignKey(
        RPGSystem, verbose_name=_("RPG system"), related_name="wikipedia_mappings", on_delete=models.CASCADE
    )
    language_code = models.CharField(_("Wikipedia language code"), max_length=20, validators=[bcp47_validator])
    title = models.CharField(_("article title"), max_length=255)
    page_id = models.PositiveBigIntegerField(_("page ID"), null=True, blank=True)
    is_approved = models.BooleanField(_("approved"), default=False, db_index=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        ordering = ["system", "language_code", "title"]
        verbose_name = _("Wikipedia article mapping")
        verbose_name_plural = _("Wikipedia article mappings")
        constraints = [
            models.UniqueConstraint(fields=["system", "language_code", "title"], name="unique_rpg_wikipedia_mapping"),
            models.UniqueConstraint(
                fields=["language_code", "page_id"],
                condition=Q(page_id__isnull=False),
                name="unique_wikipedia_page_mapping",
            ),
        ]
        indexes = [models.Index(fields=["system", "is_approved"], name="rpg_wiki_approved_idx")]

    def __str__(self):
        return f"{self.language_code}.wikipedia.org/wiki/{self.title}"


class PopularitySnapshot(models.Model):
    system = models.ForeignKey(
        RPGSystem, verbose_name=_("RPG system"), related_name="popularity_snapshots", on_delete=models.CASCADE
    )
    as_of = models.DateField(_("as of"))
    pageviews_365d = models.PositiveBigIntegerField(_("365-day pageviews"), default=0)
    wikipedia_language_count = models.PositiveSmallIntegerField(_("Wikipedia language count"), default=0)
    score = models.PositiveSmallIntegerField(_("score"), validators=[MinValueValidator(0), MaxValueValidator(1000)])
    evidence_status = models.CharField(_("evidence status"), max_length=12, choices=RPGSystem.EvidenceStatus.choices)
    provider_complete = models.BooleanField(_("provider response complete"), default=True)
    details = models.JSONField(_("details"), default=dict, blank=True)
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        ordering = ["-as_of", "system"]
        verbose_name = _("popularity snapshot")
        verbose_name_plural = _("popularity snapshots")
        constraints = [
            models.UniqueConstraint(fields=["system", "as_of"], name="unique_rpg_popularity_snapshot"),
            models.CheckConstraint(condition=Q(score__gte=0, score__lte=1000), name="rpg_snapshot_score_0_1000"),
        ]
        indexes = [models.Index(fields=["as_of", "score"], name="rpg_snapshot_date_score_idx")]

    def __str__(self):
        return f"{self.system} — {self.as_of}: {self.score}"

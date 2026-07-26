from django.db import migrations


GENRES = [
    ("fantasy", "Fantasy"),
    ("science-fiction", "Science fiction"),
    ("horror", "Horror"),
    ("mystery", "Mystery"),
    ("superhero", "Superhero"),
    ("historical", "Historical"),
    ("post-apocalyptic", "Post-apocalyptic"),
    ("urban-fantasy", "Urban fantasy"),
    ("space-opera", "Space opera"),
    ("cyberpunk", "Cyberpunk"),
    ("comedy", "Comedy"),
    ("western", "Western"),
    ("war", "War"),
    ("crime", "Crime"),
    ("romance", "Romance"),
    ("slice-of-life", "Slice of life"),
    ("folklore", "Folklore"),
    ("generic", "Generic / multi-genre"),
]

LANGUAGES = [
    ("ar", "Arabic"),
    ("cs", "Czech"),
    ("da", "Danish"),
    ("de", "German"),
    ("en", "English"),
    ("es", "Spanish"),
    ("fi", "Finnish"),
    ("fr", "French"),
    ("hu", "Hungarian"),
    ("it", "Italian"),
    ("ja", "Japanese"),
    ("ko", "Korean"),
    ("nl", "Dutch"),
    ("no", "Norwegian"),
    ("pl", "Polish"),
    ("pt", "Portuguese"),
    ("ru", "Russian"),
    ("sv", "Swedish"),
    ("tr", "Turkish"),
    ("uk", "Ukrainian"),
    ("zh-Hans", "Chinese (Simplified)"),
    ("zh-Hant", "Chinese (Traditional)"),
]


def seed_reference_data(apps, schema_editor):
    Genre = apps.get_model("rpgs", "Genre")
    CatalogLanguage = apps.get_model("rpgs", "CatalogLanguage")
    Genre.objects.bulk_create([Genre(slug=slug, name=name) for slug, name in GENRES], ignore_conflicts=True)
    CatalogLanguage.objects.bulk_create(
        [CatalogLanguage(code=code, name=name) for code, name in LANGUAGES], ignore_conflicts=True
    )


def preserve_reference_data_on_reverse(apps, schema_editor):
    # The catalog migration deliberately retains rows when reversed because
    # other apps can still reference systems. Keep its normalized reference
    # rows too; seed_reference_data is idempotent on reapplication.
    pass


class Migration(migrations.Migration):
    dependencies = [("rpgs", "0001_initial")]
    operations = [migrations.RunPython(seed_reference_data, preserve_reference_data_on_reverse)]

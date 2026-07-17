from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fellowships", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="fellowship",
            name="is_public",
            field=models.BooleanField(default=False, verbose_name="public fellowship"),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("profiles", "0005_copy_nickname_to_name_and_remove_nickname"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="is_public",
            field=models.BooleanField(default=False, verbose_name="public profile"),
        ),
    ]

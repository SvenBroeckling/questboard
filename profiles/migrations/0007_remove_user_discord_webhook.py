from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("profiles", "0006_user_is_public"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="user",
            name="discord_webhook",
        ),
    ]

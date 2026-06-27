from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("gatherings", "0008_scheduling_date_polls"),
    ]

    operations = [
        migrations.RenameField(
            model_name="gathering",
            old_name="campaign",
            new_name="session_name",
        ),
        migrations.AlterField(
            model_name="gathering",
            name="session_name",
            field=models.CharField(max_length=200, verbose_name="session name"),
        ),
    ]

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("profiles", "0008_rpg_preferences")]

    operations = [
        migrations.AddField(
            model_name="rpgsystemsuggestion",
            name="category",
            field=models.CharField(
                blank=True,
                choices=[
                    ("player_seeking_group", "Looking for a group as Player"),
                    ("group_seeking_gm", "Group looking for a GM"),
                    ("gm_available", "Available as GM"),
                ],
                max_length=32,
                null=True,
            ),
        ),
        migrations.AddField(
            model_name="rpgsystemsuggestion",
            name="suggested_system",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="pending_suggestions",
                to="rpgs.rpgsystem",
            ),
        ),
    ]

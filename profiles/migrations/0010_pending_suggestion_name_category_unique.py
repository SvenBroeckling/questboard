from django.db import migrations, models
from django.db.models.functions import Lower


class Migration(migrations.Migration):
    dependencies = [("profiles", "0009_rpg_suggestion_private_drafts")]

    operations = [
        migrations.AddConstraint(
            model_name="rpgsystemsuggestion",
            constraint=models.UniqueConstraint(
                Lower("suggested_name"),
                "submitted_by",
                "category",
                condition=models.Q(("category__isnull", False), ("status", "pending")),
                name="profiles_unique_pending_suggestion_name_category",
            ),
        ),
    ]

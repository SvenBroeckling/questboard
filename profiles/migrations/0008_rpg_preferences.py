import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("profiles", "0007_remove_user_discord_webhook"),
        ("rpgs", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="UserRPGPreference",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "category",
                    models.CharField(
                        choices=[
                            ("player_seeking_group", "Looking for a group as Player"),
                            ("group_seeking_gm", "Group looking for a GM"),
                            ("gm_available", "Available as GM"),
                        ],
                        max_length=32,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "rpg_system",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="user_preferences",
                        to="rpgs.rpgsystem",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="rpg_preferences",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": (
                    "category",
                    "-rpg_system__popularity_index",
                    models.OrderBy(models.F("rpg_system__curated_rank"), nulls_last=True),
                    "rpg_system__name",
                ),
            },
        ),
        migrations.CreateModel(
            name="RPGSystemSuggestion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("suggested_name", models.CharField(max_length=200)),
                ("reference_url", models.URLField(blank=True)),
                ("notes", models.TextField(blank=True)),
                (
                    "status",
                    models.CharField(
                        choices=[("pending", "Pending"), ("approved", "Approved"), ("rejected", "Rejected")],
                        default="pending",
                        max_length=10,
                    ),
                ),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "approved_system",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="approved_suggestions",
                        to="rpgs.rpgsystem",
                    ),
                ),
                (
                    "reviewed_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="reviewed_rpg_system_suggestions",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "submitted_by",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="rpg_system_suggestions",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"ordering": ("-created_at",)},
        ),
        migrations.AddConstraint(
            model_name="userrpgpreference",
            constraint=models.UniqueConstraint(
                fields=("user", "rpg_system", "category"), name="profiles_unique_user_rpg_preference"
            ),
        ),
        migrations.AddConstraint(
            model_name="rpgsystemsuggestion",
            constraint=models.CheckConstraint(
                condition=~models.Q(suggested_name__regex=r"^\s*$"),
                name="profiles_suggestion_name_not_blank",
            ),
        ),
        migrations.AddConstraint(
            model_name="rpgsystemsuggestion",
            constraint=models.CheckConstraint(
                condition=(
                    (
                        models.Q(status="pending")
                        & models.Q(approved_system__isnull=True)
                        & models.Q(reviewed_by__isnull=True)
                        & models.Q(reviewed_at__isnull=True)
                    )
                    | (
                        models.Q(status="rejected")
                        & models.Q(approved_system__isnull=True)
                        & models.Q(reviewed_at__isnull=False)
                    )
                    | (
                        models.Q(status="approved")
                        & models.Q(approved_system__isnull=False)
                        & models.Q(reviewed_at__isnull=False)
                    )
                ),
                name="profiles_suggestion_moderation_shape",
            ),
        ),
    ]

from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("fellowships", "0006_alter_fellowshipinvitation_registration_user"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="FellowshipAvailability",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("date", models.DateField(verbose_name="available date")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="created at")),
                (
                    "fellowship",
                    models.ForeignKey(
                        on_delete=models.deletion.CASCADE,
                        related_name="availabilities",
                        to="fellowships.fellowship",
                        verbose_name="fellowship",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=models.deletion.CASCADE,
                        related_name="fellowship_availabilities",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="user",
                    ),
                ),
            ],
            options={
                "verbose_name": "fellowship availability",
                "verbose_name_plural": "fellowship availabilities",
                "ordering": ["date"],
            },
        ),
        migrations.AddConstraint(
            model_name="fellowshipavailability",
            constraint=models.UniqueConstraint(
                fields=("fellowship", "user", "date"), name="unique_fellowship_availability"
            ),
        ),
    ]

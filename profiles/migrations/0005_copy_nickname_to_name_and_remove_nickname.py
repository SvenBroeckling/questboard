from django.db import migrations


def copy_nickname_to_name(apps, schema_editor):
    User = apps.get_model("profiles", "User")
    for user in User.objects.exclude(nickname="").iterator():
        name = (user.name or "").strip()
        nickname = user.nickname.strip()
        if nickname and (not name or name.casefold() == "unknown"):
            user.name = nickname
            user.save(update_fields=["name"])


class Migration(migrations.Migration):
    dependencies = [
        ("profiles", "0004_user_nickname"),
    ]

    operations = [
        migrations.RunPython(copy_nickname_to_name, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="user",
            name="nickname",
        ),
    ]

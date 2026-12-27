from django.db import migrations


def create_missing_profiles(apps, schema_editor):
    User = apps.get_model('userauths', 'User')
    Profile = apps.get_model('userauths', 'Profile')
    for user in User.objects.filter(profile__isnull=True).iterator():
        full_name = f'{user.first_name} {user.last_name}'.strip()
        Profile.objects.create(user=user, full_name=full_name or user.username or user.email)


class Migration(migrations.Migration):

    dependencies = [
        ('userauths', '0002_case_insensitive_email_manager'),
    ]

    operations = [
        migrations.RunPython(create_missing_profiles, migrations.RunPython.noop),
    ]

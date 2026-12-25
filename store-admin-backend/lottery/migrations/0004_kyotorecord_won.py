from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('lottery', '0003_passcode_access'),
    ]

    operations = [
        migrations.AddField(
            model_name='kyotorecord',
            name='won',
            field=models.BooleanField(default=False),
        ),
    ]

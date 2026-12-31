from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('leads', '0068_waitinglistfollowupsetting')]

    operations = [
        migrations.AddField(
            model_name='followupnoterequirement',
            name='user_overrides',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]

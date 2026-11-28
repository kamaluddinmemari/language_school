from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0056_settlementrecord'),
    ]

    operations = [
        migrations.AddField(
            model_name='userhotkeysetting',
            name='daily_task_settings',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('leads', '0062_fix_moved_dropout_callers')]

    operations = [
        migrations.CreateModel(
            name='FollowupTitle',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('followup_type', models.CharField(max_length=30, unique=True)),
                ('title', models.CharField(max_length=120)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('class_management', '0052_classsurveyresponse_completed_at'),
    ]

    operations = [
        migrations.AddField(
            model_name='classsurveyquestion',
            name='is_feedback',
            field=models.BooleanField(default=False),
        ),
    ]

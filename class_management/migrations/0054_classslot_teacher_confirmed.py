from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('class_management', '0053_classsurveyquestion_is_feedback'),
    ]

    operations = [
        migrations.AddField(
            model_name='classslot',
            name='teacher_confirmed',
            field=models.BooleanField(default=False, help_text='استاد این کلاس برای این ترم قطعی تأیید شده است'),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('class_management', '0062_term_missed_exam_archive')]

    operations = [
        migrations.AddField(
            model_name='weakstudentparentcall',
            name='no_answer',
            field=models.BooleanField(default=False),
        ),
    ]

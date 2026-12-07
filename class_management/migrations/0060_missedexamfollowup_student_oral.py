import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('class_management', '0059_missedexamfollowup'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='missedexamfollowup',
            name='student',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='missed_exam_followups', to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='missedexamfollowup',
            name='first_name',
            field=models.CharField(blank=True, default='', max_length=150),
        ),
        migrations.AddField(
            model_name='missedexamfollowup',
            name='national_code',
            field=models.CharField(blank=True, default='', max_length=32),
        ),
        migrations.AlterField(
            model_name='missedexamfollowup',
            name='exam_type',
            field=models.CharField(
                choices=[
                    ('midterm', 'میان‌ترم'), ('final', 'پایان‌ترم'),
                    ('writing1', 'Writing 1'), ('writing2', 'Writing 2'), ('oral', 'Oral'),
                ],
                max_length=12,
            ),
        ),
    ]

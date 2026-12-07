from django.db import migrations, models


def copy_exam_type_to_list(apps, schema_editor):
    Followup = apps.get_model('class_management', 'MissedExamFollowup')
    for row in Followup.objects.all().only('id', 'exam_type', 'exam_types').iterator():
        if not row.exam_types:
            row.exam_types = [row.exam_type] if row.exam_type else []
            row.save(update_fields=['exam_types'])


class Migration(migrations.Migration):
    dependencies = [('class_management', '0060_missedexamfollowup_student_oral')]

    operations = [
        migrations.AddField(
            model_name='missedexamfollowup',
            name='phone',
            field=models.CharField(blank=True, default='', max_length=32),
        ),
        migrations.AddField(
            model_name='missedexamfollowup',
            name='exam_types',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.RunPython(copy_exam_type_to_list, migrations.RunPython.noop),
    ]

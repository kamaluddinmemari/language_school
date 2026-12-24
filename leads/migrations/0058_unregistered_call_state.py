from django.db import migrations, models


def backfill_no_answer(apps, schema_editor):
    Student = apps.get_model('leads', 'UnregisteredStudent')
    Followup = apps.get_model('leads', 'UnregisteredStudentFollowup')
    latest = {}
    for student_id, note in Followup.objects.order_by('followed_up_at', 'id').values_list('student_id', 'note'):
        latest[student_id] = note or ''
    ids = [pk for pk, note in latest.items() if any(t in note for t in ('جواب نداد', 'پاسخگو نبود', 'جوابگو نبود'))]
    for start in range(0, len(ids), 500):
        Student.objects.filter(pk__in=ids[start:start + 500], contacted=True).update(no_answer=True, contacted=False)


class Migration(migrations.Migration):
    dependencies = [('leads', '0057_unregisteredstudent_suggested_level')]
    operations = [
        migrations.AddField('unregisteredstudent', 'no_answer', models.BooleanField(default=False)),
        migrations.AddField('unregisteredstudent', 'last_change_at', models.DateTimeField(blank=True, null=True)),
        migrations.AddField('unregisteredstudent', 'last_change_text', models.CharField(blank=True, default='', max_length=255)),
        migrations.RunPython(backfill_no_answer, migrations.RunPython.noop),
    ]

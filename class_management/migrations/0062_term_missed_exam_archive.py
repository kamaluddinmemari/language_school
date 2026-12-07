from django.db import migrations, models
from django.db.models import Count, Max, Q


def archive_already_contacted_terms(apps, schema_editor):
    Term = apps.get_model('class_management', 'Term')
    Followup = apps.get_model('class_management', 'MissedExamFollowup')
    for term_id in Followup.objects.values_list('term_id', flat=True).distinct().iterator():
        stats = Followup.objects.filter(term_id=term_id).aggregate(
            total=Count('id'), pending=Count('id', filter=Q(contacted_at__isnull=True)),
            last_contact=Max('contacted_at'),
        )
        if stats['total'] and not stats['pending'] and stats['last_contact']:
            Term.objects.filter(pk=term_id, missed_exam_archived_at__isnull=True).update(
                missed_exam_archived_at=stats['last_contact'],
            )


class Migration(migrations.Migration):
    dependencies = [('class_management', '0061_missedexamfollowup_phone_exam_types')]

    operations = [
        migrations.AddField(
            model_name='term',
            name='missed_exam_archived_at',
            field=models.DateTimeField(blank=True, null=True, help_text='زمان انتقال خودکار فهرست آزمون‌نداده‌ها به بایگانی پس از ثبت نتیجهٔ تماس همهٔ ردیف‌ها'),
        ),
        migrations.RunPython(archive_already_contacted_terms, migrations.RunPython.noop),
    ]

from django.db import migrations, models


def backfill_completed_at(apps, schema_editor):
    Response = apps.get_model('class_management', 'ClassSurveyResponse')
    for item in Response.objects.filter(completed=True, completed_at=None):
        Response.objects.filter(pk=item.pk).update(completed_at=item.contacted_at or item.updated_at)


class Migration(migrations.Migration):

    dependencies = [('class_management', '0051_global_dropout_reference')]

    operations = [
        migrations.AddField(
            model_name='classsurveyresponse',
            name='completed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(backfill_completed_at, migrations.RunPython.noop),
    ]

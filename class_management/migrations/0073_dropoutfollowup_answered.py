from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def backfill(apps, schema_editor):
    model = apps.get_model('class_management', 'DropoutExtractFollowUp')
    for row in model.objects.filter(contacted=True, no_answer=False, not_coming=False, contacted_at__isnull=False):
        model.objects.filter(pk=row.pk).update(answered_at=row.contacted_at, answered_by_id=row.updated_by_id or row.assigned_to_id)


class Migration(migrations.Migration):
    dependencies = [('class_management', '0072_dropoutfollowup_last_change'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.AddField('dropoutextractfollowup', 'answered_at', models.DateTimeField(blank=True, null=True)),
        migrations.AddField('dropoutextractfollowup', 'answered_by', models.ForeignKey(
            blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to=settings.AUTH_USER_MODEL)),
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]

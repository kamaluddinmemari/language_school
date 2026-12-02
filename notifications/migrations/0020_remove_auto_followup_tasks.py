from django.db import migrations


def remove_auto_tasks(apps, schema_editor):
    DailyTask = apps.get_model('notifications', 'DailyTask')
    DailyTask.objects.filter(source_key__startswith='followup:').delete()


class Migration(migrations.Migration):
    dependencies = [('notifications', '0019_dailytask_followup_source')]
    operations = [migrations.RunPython(remove_auto_tasks, migrations.RunPython.noop)]

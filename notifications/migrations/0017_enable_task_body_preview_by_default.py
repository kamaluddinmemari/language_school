from django.db import migrations, models


def enable_for_existing_tasks(apps, schema_editor):
    DailyTask = apps.get_model('notifications', 'DailyTask')
    DailyTask.objects.all().update(show_body_with_title=True)


def disable_for_rollback(apps, schema_editor):
    DailyTask = apps.get_model('notifications', 'DailyTask')
    DailyTask.objects.all().update(show_body_with_title=False)


class Migration(migrations.Migration):
    dependencies = [('notifications', '0016_dailytask_show_body_with_title')]
    operations = [
        migrations.RunPython(enable_for_existing_tasks, disable_for_rollback),
        migrations.AlterField(
            model_name='dailytask',
            name='show_body_with_title',
            field=models.BooleanField(default=True, help_text='متن پیام در کنار عنوان تسک نمایش داده شود'),
        ),
    ]
